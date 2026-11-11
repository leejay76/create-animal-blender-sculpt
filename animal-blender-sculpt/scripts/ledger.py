#!/usr/bin/env python3
"""ledger.py —— 生产台账、阶段状态表与状态查询（细则 09 §7.1–§7.5）。

纯 Python。台账只增不改：修正是新增记录并引用被修正的记录；每条记录带前一条的哈希，篡改可被发现。
并行任务写共享状态时用锁文件串行化并以原子替换写入；名称必须是安全标识。
生产台账与 skill 之外的任何“吸收台账”无关，只记录本资产的生产过程。
命令：
  append  --ledger F --op 操作 --tag 标签 [--metrics JSON] [--artifacts JSON] [--contract DIR] [--corrects SEQ]
  stage   --state F --stage 阶段 --fingerprint H [--done]      阶段幂等：已完成且指纹相同则跳过
  status  --ledger F --state F [--contract DIR] [--selfproof F]  单一命令输出结构化状态
  verify  --ledger F                                           校验哈希链
退出码：0 成功，1 校验失败或阶段已完成（跳过），2 输入错误。
"""
import argparse
import json
import os
import sys
import time

from abs_common import atomic_write_json, now_iso, require_safe_name, sha256_obj

OPS = {"contract", "register", "freeze_camera", "unfreeze_camera", "build", "fit", "sculpt", "repair", "rollback",
       "gate_eval", "holdout_eval", "freeze_part", "unfreeze_part", "modify_part", "reaccept_part", "refreeze_part",
       "snapshot", "selfproof", "render", "bake", "export", "decision", "view_role_change", "calibrate"}


class _Lock:
    """锁文件串行化（09 §7.4）。"""

    def __init__(self, path, timeout=30.0):
        self.path, self.timeout, self.fd = path + ".lock", timeout, None

    def __enter__(self):
        t0 = time.time()
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                if time.time() - t0 > self.timeout:
                    raise TimeoutError("台账被占用超过 %.0f 秒：%s" % (self.timeout, self.path))
                time.sleep(0.05)

    def __exit__(self, *exc):
        os.close(self.fd)
        os.remove(self.path)


def read_ledger(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def append(path, op, tag, input_fingerprint="", metrics=None, artifacts=None, contract_version=None, corrects=None, note=""):
    """追加一条台账记录。字段：序号、操作、标签、输入指纹、度量、产物引用、时间、契约版本（09 §7.1）。"""
    if op not in OPS:
        raise ValueError("未登记的操作 %r；可用：%s" % (op, "、".join(sorted(OPS))))
    require_safe_name(tag)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with _Lock(path):
        recs = read_ledger(path)
        if corrects is not None and not any(r["seq"] == corrects for r in recs):
            raise ValueError("被修正的记录 %r 不存在" % corrects)
        rec = {"seq": len(recs) + 1, "op": op, "tag": tag, "input_fingerprint": input_fingerprint,
               "metrics": metrics or {}, "artifacts": artifacts or [], "time": now_iso(),
               "contract_version": contract_version, "corrects": corrects, "note": note,
               "prev_hash": recs[-1]["hash"] if recs else ""}
        rec["hash"] = sha256_obj(rec)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def verify_chain(path):
    """校验台账哈希链与序号连续。返回问题列表（空为通过）。"""
    problems, prev = [], ""
    for i, r in enumerate(read_ledger(path), 1):
        body = {k: v for k, v in r.items() if k != "hash"}
        if r.get("seq") != i:
            problems.append("第 %d 条序号不连续" % i)
        if r.get("prev_hash") != prev:
            problems.append("第 %d 条前序哈希不符（台账被改动或删除）" % i)
        if sha256_obj(body) != r.get("hash"):
            problems.append("第 %d 条内容哈希不符（记录被改动）" % i)
        prev = r.get("hash", "")
    return problems


def stage_mark(state_path, stage, fingerprint, done=False):
    """阶段状态表（09 §7.3）。返回 'skip'（已完成且输入指纹相同）、'run'（应执行）或 'done'（已登记完成）。"""
    require_safe_name(stage)
    with _Lock(state_path):
        state = {}
        if os.path.exists(state_path):
            with open(state_path, encoding="utf-8") as f:
                state = json.load(f)
        cur = state.get(stage)
        if not done:
            return "skip" if (cur and cur.get("done") and cur.get("fingerprint") == fingerprint) else "run"
        state[stage] = {"done": True, "fingerprint": fingerprint, "time": now_iso()}
        atomic_write_json(state_path, state)
        return "done"


def versioned_path(path):
    """已存在的产物不覆盖，新结果写新版本：name.ext → name.v2.ext …（09 §7.3）。"""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists("%s.v%d%s" % (root, n, ext)):
        n += 1
    return "%s.v%d%s" % (root, n, ext)


def status(ledger_path, state_path, contract_dir=None, selfproof_path=None):
    """结构化状态：各阶段完成情况、台账条数、各视图角色与配准角度、冻结状态、契约哈希是否匹配、检查器自证状态。"""
    recs = read_ledger(ledger_path)
    out = {"ledger_records": len(recs), "ledger_chain_problems": verify_chain(ledger_path), "stages": {},
           "views": {}, "cameras_frozen": False, "contract_match": None, "selfproof": None,
           "unfreeze_count": sum(1 for r in recs if r["op"] in ("unfreeze_camera", "unfreeze_part")),
           "repair_rounds": sum(1 for r in recs if r["op"] == "repair")}
    if state_path and os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as f:
            out["stages"] = json.load(f)
    if contract_dir:
        import contract as _c
        ok, problems = _c.verify(contract_dir)
        out["contract_match"] = ok
        out["contract_problems"] = problems
        c = _c._load(contract_dir)
        out["contract_version"] = c["contract_version"]
        out["cameras_frozen"] = c.get("cameras") is not None
        for v in c["views"]:
            cam = (c.get("cameras") or {}).get(v["id"], {}).get("camera")
            out["views"][v["id"]] = {"role": v["role"], "az": cam["az"] if cam else None, "el": cam["el"] if cam else None}
    if selfproof_path and os.path.exists(selfproof_path):
        with open(selfproof_path, encoding="utf-8") as f:
            sp = json.load(f)
        out["selfproof"] = {k: v.get("certified") for k, v in sp.get("checkers", {}).items()}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("append"); a.add_argument("--ledger", required=True); a.add_argument("--op", required=True); a.add_argument("--tag", required=True)
    a.add_argument("--fingerprint", default=""); a.add_argument("--metrics"); a.add_argument("--artifacts"); a.add_argument("--contract"); a.add_argument("--corrects", type=int); a.add_argument("--note", default="")
    a = sub.add_parser("stage"); a.add_argument("--state", required=True); a.add_argument("--stage", required=True); a.add_argument("--fingerprint", required=True); a.add_argument("--done", action="store_true")
    a = sub.add_parser("status"); a.add_argument("--ledger", required=True); a.add_argument("--state"); a.add_argument("--contract"); a.add_argument("--selfproof")
    a = sub.add_parser("verify"); a.add_argument("--ledger", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "append":
            ver = None
            if args.contract:
                import contract as _c
                ok, problems = _c.verify(args.contract)
                if not ok:
                    print("CONTRACT_MISMATCH: %s" % "；".join(problems))
                    return 1
                ver = _c._load(args.contract)["contract_version"]
            rec = append(args.ledger, args.op, args.tag, args.fingerprint, json.loads(args.metrics) if args.metrics else None,
                         json.loads(args.artifacts) if args.artifacts else None, ver, args.corrects, args.note)
            print(json.dumps({"seq": rec["seq"], "hash": rec["hash"]}, ensure_ascii=False))
            return 0
        if args.cmd == "stage":
            r = stage_mark(args.state, args.stage, args.fingerprint, args.done)
            print(r)
            return 1 if r == "skip" else 0
        if args.cmd == "status":
            print(json.dumps(status(args.ledger, args.state, args.contract, args.selfproof), ensure_ascii=False, indent=1))
            return 0
        if args.cmd == "verify":
            p = verify_chain(args.ledger)
            print(json.dumps({"problems": p}, ensure_ascii=False))
            return 1 if p else 0
    except (ValueError, KeyError, OSError, json.JSONDecodeError, TimeoutError) as e:
        print("INPUT_ERROR: %s" % e)
        return 2
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
