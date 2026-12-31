import argparse, csv, subprocess, sys, struct, math
import heapq
import shutil
import tempfile
from pathlib import Path

FIELDS = "case,Ns,n,Nc,Rs,rc,Rci,Rco,R_BSC,BER_rep,RI_pair,er_fixed,RI_fixed,status,er".split(",")
FAILED = "信源译码失败，无法统计"

def aligned_metrics(x, y, total):
    if len(x) != len(y) or len(x) != (total + 7) // 8 or total <= 0:
        raise ValueError("信道长度不符")
    if (x[-1] | y[-1]) & ((1 << (-total % 8)) - 1):
        raise ValueError("检测到非零补位")
    nx = int.from_bytes(x, "big")
    ny = int.from_bytes(y, "big")
    both = (nx & ny).bit_count()
    ones_x, ones_y = nx.bit_count(), ny.bit_count()
    cells = [total - ones_x - ones_y + both, ones_y - both, ones_x - both, both]
    value = 0.0
    for i,c in enumerate(cells):
        if c:
            row = cells[i&2]+cells[(i&2)+1]
            col = cells[i&1]+cells[(i&1)+2]
            value += c/total*math.log2(c*total/(row*col))
    def entropy(ones):
        return sum(-k/total*math.log2(k/total) for k in (ones, total-ones) if k)
    return entropy(ones_x), entropy(ones_y), value


def transmit(cli, d, x, m, p):
    (d/"xin.bin").write_bytes(x)
    cli("bsc_channel", "--input", "xin.bin", "--output", "ch_bits.bin", "--p", p)
    path = d/"ch_bits.bin"
    y = path.read_bytes()
    if len(y) != len(x) or not y:
        raise ValueError("信道输出长度不符")
    if m % 8:
        y = y[:-1] + bytes([y[-1] & (255 << (-m % 8))])
        path.write_bytes(y)
    cli("channel_metrics", "--input", "xin.bin", "--output", "ch_bits.bin",
        "--metrics", "ch_metrics.csv")
    with (d/"ch_metrics.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = {r["metric"]: float(r["value"]) for r in csv.DictReader(f)}
    names = ("H(X)", "H(Y)", "I(X;Y)")
    observed = tuple(rows[k] for k in names)
    full = aligned_metrics(x, y, 8*len(x))
    if any(not math.isclose(u,v,rel_tol=0,abs_tol=1e-9) for u,v in zip(full,observed)):
        raise ValueError("信道指标与逐位联合频率不一致")
    valid = aligned_metrics(x,y,m) if m % 8 else full
    if p == 0:
        if x != y:
            raise ValueError("无噪声信道改变了码字")
        valid = (valid[0], valid[0], valid[0])
    with (d/"ch_metrics_valid.csv").open("w",encoding="utf-8",newline="") as f:
        w = csv.writer(f,lineterminator="\n")
        w.writerow(["valid_bits","H_input","H_output","I_xy"])
        w.writerow([m,*valid])
    return y, valid

def run(case, d, a, uniform=None):
    d.mkdir()
    def cli(name, *args, allow_fail=False):
        script = Path(__file__).resolve().parent/"modules"/(name+".py")
        r = subprocess.run([sys.executable, str(script), *map(str,args)],
                           cwd=d, capture_output=True)
        if r.returncode:
            if allow_fail and r.returncode==3:
                (d/"decoder.log").write_bytes(r.stderr)
                return False
            sys.stderr.buffer.write(r.stderr)
            sys.exit(r.returncode)
        return True

    huff, rep = case in (2,4), case in (3,4)
    p = 0.05 if rep else 0
    if case == 3 and uniform is not None:
        shutil.copyfile(uniform, d/"src_bits.bin")
    elif huff and a.sample:
        (d/"src_bits.bin").write_bytes(a.sample.read_bytes())
    else:
        cli("dms_source","--size",a.size,"--p0",0.2 if huff else 0.5,
            "--seed",a.seed,"--out","src_bits.bin")
    cli("source_metrics","--in","src_bits.bin","--dist","src_dist.csv",
        "--metrics","src_metrics.csv")
    raw = (d/"src_bits.bin").read_bytes()
    n, payload = 8*len(raw), raw
    if huff:
        cli("huffman_encode","--in","src_bits.bin","--dist","src_dist.csv","--out","huff.enc")
        cli("source_code_metrics","--raw","src_bits.bin","--code","huff.enc",
            "--metrics","srccode_metrics.csv")
        buf = (d/"huff.enc").read_bytes()
        magic,size,n,count = struct.unpack("<4sIII",buf[:16])
        if magic!=b"HUFF" or size!=len(raw) or not n or not 1<=count<=256:
            raise ValueError("HUFF 头无效")
        length = (n+7)//8
        if len(buf)<16+3*count+length:
            raise ValueError("HUFF 文件过短")
        (d/"huff.meta").write_bytes(buf[:-length])
        payload = buf[-length:]
    (d/"payload.bin").write_bytes(payload)
    m, x = n, payload
    if rep:
        cli("rep3_encode","--in","payload.bin","--valid-bits",n,"--out","rep.enc")
        buf = (d/"rep.enc").read_bytes()
        if struct.unpack("<4sII",buf[:12]) != (b"REP3",3,n):
            raise ValueError("REP3 头无效")
        (d/"rep.meta").write_bytes(buf[:12])
        m, x = 3*n, buf[12:]
    z, channel = transmit(cli,d,x,m,p)
    if rep:
        (d/"received.enc").write_bytes((d/"rep.meta").read_bytes()+z)
        cli("rep3_decode","--in","received.enc","--out","ch_dec.bin")
        cli("channel_code_metrics","--raw","payload.bin","--code","rep.enc",
            "--dec","ch_dec.bin","--metrics","chcode_metrics.csv")
        z = (d/"ch_dec.bin").read_bytes()
    ok = True
    if huff:
        (d/"received.huff").write_bytes((d/"huff.meta").read_bytes()+z)
        opt = ["--estimate","estimate.bin"] if a.fixed_estimate else []
        ok = cli("huffman_decode","--in","received.huff","--out","src_dec.bin",*opt,allow_fail=True)
    else:
        (d/"src_dec.bin").write_bytes(z)
    def metric(file, field):
        with (d/file).open(encoding="utf-8-sig",newline="") as f:
            return float(next(csv.DictReader(f))[field])
    ns = 8*len(raw)
    rc = m/ns
    er = ri = er_fixed = ri_fixed = "NA"
    if ok:
        result = (d/"src_dec.bin").read_bytes()
        ok = len(result)==len(raw)
        if ok:
            er = sum((u^v).bit_count() for u,v in zip(raw,result))/ns
            ri = aligned_metrics(raw,result,ns)[2]
    if not ok and a.fixed_estimate:
        fixed = (d/"estimate.bin").read_bytes()
        if len(fixed)!=len(raw):
            raise ValueError("辅助估计长度错误")
        er_fixed = sum((u^v).bit_count() for u,v in zip(raw,fixed))/ns
        ri_fixed = aligned_metrics(raw,fixed,ns)[2]
    if p==0 and (not ok or er!=0):
        raise ValueError("无噪声回环失败")
    if not ok:
        er = FAILED
    return [case,ns,n,m,metric("src_metrics.csv","H_binary_DMS"),rc,
            *[rc*value for value in channel],
            metric("chcode_metrics.csv","BER") if rep else "NA",
            ri,er_fixed,ri_fixed,"OK" if ok else "DECODE_FAIL",er]


def theory(case):
    def h(q):
        return -q * math.log2(q) - (1-q) * math.log2(1-q)

    compressed, noisy = case in (2, 4), case in (3, 4)
    rc = 1
    if compressed:
        weights = [4 ** symbol.bit_count() for symbol in range(256)]
        heapq.heapify(weights)
        cost = 0
        while len(weights) > 1:
            joint = heapq.heappop(weights) + heapq.heappop(weights)
            cost += joint
            heapq.heappush(weights, joint)
        rc = cost / (5**8 * 8)
    if noisy:
        rc *= 3
    er = {1: 0, 2: 0, 3: 0.00725, 4: None}[case]
    return [h(0.2) if compressed else 1, rc, rc, rc, rc*(1-h(0.05)) if noisy else rc, er]


def course_results(a):
    keys = ["R_S", "r_c", "R_ci", "R_co", "R_I", "e_r"]
    units = ["信息比特/秒"] * 5 + ["无量纲"]
    units[1] = "数据比特/秒"
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        script = Path(__file__).resolve().parent / "modules" / "simulate_channel_nonideal.py"
        case3 = tmp / "data" / "case3"
        subprocess.run([sys.executable, str(script), "--output-dir", str(case3),
                        "--p", "0.05", "--seed", "42"], check=True, stdout=subprocess.DEVNULL)
        uniform = case3 / "src_bits_uniform.bin"
        for case in range(1, 5):
            work = tmp / f"case{case}"
            row = run(case, work, a, uniform)
            dest = tmp / "data" / work.name
            dest.mkdir(parents=True, exist_ok=True)
            measured = row[4:9] + [row[-1]]
            if case == 3:
                for f, other in [("xin.bin", "channel_encoded_nonideal.bin"),
                                 ("ch_bits.bin", "channel_output_nonideal.bin"),
                                 ("ch_dec.bin", "decoded_nonideal.bin")]:
                    if (work / f).read_bytes() != (dest / other).read_bytes():
                        raise ValueError(f"3.2.3 与独立仿真不一致：{f}")
                with (dest / "scenario_channel_nonideal.csv").open(encoding="utf-8-sig") as f:
                    values = {r["metric"]: float(r["value"]) for r in csv.DictReader(f)}
                if any(abs(values[k]-v) > 1e-9 for k,v in zip(keys, measured)):
                    raise ValueError("3.2.3 六项指标与独立仿真不一致")
            if (work / "decoder.log").exists():
                shutil.copyfile(work / "decoder.log", dest / "decoder.log")
            with (dest / "summary.csv").open("w", encoding="utf-8", newline="") as f:
                csv.writer(f, lineterminator="\n").writerows([FIELDS, row])
            with (dest / "comparison.csv").open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(["metric", "unit", "theory", "measured", "absolute_error"])
                for key, unit, pred, val in zip(keys, units, theory(case), measured):
                    error = abs(pred-val) if pred is not None and isinstance(val, (int,float)) else "NA"
                    w.writerow([key, unit, pred if pred is not None else "NA", val, error])
            print(work.name, row[-2], row[-1])
        pending = []
        for src in (tmp / "data").glob("case*/*"):
            target = a.out / src.parent.name / src.name
            if target.parent.is_symlink() or target.is_symlink():
                raise ValueError(f"结果路径不能为符号链接：{target}")
            if target.exists():
                old, new = target.read_bytes(), src.read_bytes()
                if src.suffix in (".csv", ".log"):
                    old, new = [v.replace(b"\r\n", b"\n") for v in (old, new)]
                if old != new:
                    raise ValueError(f"已有不同结果 {target}，请改用新输出目录")
            else:
                pending.append((src, target))
        for src, target in pending:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f:
                f.write(src.read_bytes())

if __name__=="__main__":
    p=argparse.ArgumentParser(description="运行信息传输系统四场景仿真。")
    p.add_argument("--out",type=Path,required=True,help="输出目录，课程模式可指定 data，详细模式使用新目录")
    p.add_argument("--course-results",action="store_true",
                   help="按 case1 至 case4 输出结果，默认使用 data/src_bits.bin，场景 3 使用种子 42 生成均匀信源")
    p.add_argument("--size",type=int,default=65536,help="生成的信源字节数，默认 65536")
    p.add_argument("--seed",type=int,default=20261224,help="信源种子，默认 20261224，信道种子固定为 42")
    p.add_argument("--case4-only",action="store_true",help="仅运行 3.2.4")
    p.add_argument("--fixed-estimate",action="store_true",help="失败时额外报告截长补零估计")
    p.add_argument("--sample",type=Path,help="为场景 2 和 4 提供 P(0)=0.2 的原始字节文件")
    a=p.parse_args()
    try:
        if a.course_results:
            if a.case4_only or a.fixed_estimate or a.size != 65536:
                p.error("课程模式固定四场景、65536 字节、严格译码")
            if a.sample is None:
                a.sample = Path(__file__).resolve().parents[1] / "data" / "src_bits.bin"
            if a.sample.stat().st_size != a.size:
                p.error("课程样本须为 65536 字节")
            course_results(a)
            sys.exit(0)
        if a.size<=0 or a.out.exists():
            p.error("大小应为正且输出目录须不存在")
        a.out.mkdir(parents=True)
        with (a.out/"summary.csv").open("w",encoding="utf-8",newline="") as f:
            w=csv.writer(f,lineterminator="\n")
            w.writerow(FIELDS)
            for case in ([4] if a.case4_only else range(1,5)):
                row=run(case,a.out/f"case{case}",a)
                w.writerow(row)
                print(case,row[-2],row[-1])
    except (ValueError,struct.error) as exc:
        p.error(str(exc))
    except OSError as exc:
        print(exc,file=sys.stderr)
        sys.exit(1)

