import argparse
import sys
import csv
from math import log2
from pathlib import Path
from struct import unpack

HEADER = "<4sII"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def validate(data, n):
    check(1 <= n <= 0xffffffff, "有效位数必须是正的 32 位无符号数")
    check(len(data) == (n + 7) // 8, "字节数与有效位数不匹配")
    check(data[-1] & ((1 << (-n % 8)) - 1) == 0, "非零填充位")


def bit(data, i):
    return (data[i // 8] >> (7 - i % 8)) & 1


def parse(data):
    check(len(data) >= 12, "REP3 头部不完整")
    magic, repeat, n = unpack(HEADER, data[:12])
    check((magic, repeat) == (b"REP3", 3), "文件标识或码长不正确")
    check(1 <= n <= 0xffffffff, "信息位长度无效")
    body = data[12:]
    check(len(body) == (3 * n + 7) // 8, "重复码载荷长度错误")
    check(body[-1] & ((1 << (-3 * n % 8)) - 1) == 0, "码流补位不为零")
    return n, body


def h2(q):
    if q == 0 or q == 1:
        return 0.0
    return -q * log2(q) - (1 - q) * log2(1 - q)


def measure(raw, code, dec):
    n, body = parse(code)
    validate(raw, n)
    validate(dec, n)
    for j in range(3 * n):
        check(bit(body, j) == bit(raw, j // 3), "编码文件与原始数据不匹配")
    errors = sum((a ^ b).bit_count() for a, b in zip(raw, dec))
    q = 1 - sum(b.bit_count() for b in raw) / n
    info = n * h2(q)
    u, v = len(raw), len(code)
    return u / v, errors / n, info / u, info / v


def main(a):
    values = measure(a.raw.read_bytes(), a.code.read_bytes(), a.dec.read_bytes())
    a.metrics.parent.mkdir(parents=True, exist_ok=True)
    with a.metrics.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["compression_ratio", "BER", "R_before", "R_after"])
        writer.writerow(values)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="计算压缩比、误码率和编码前后的信息传输率。", allow_abbrev=False)
    parser.add_argument("--raw", type=Path, required=True, help="编码前无头文件")
    parser.add_argument("--code", type=Path, required=True, help="发送端干净 REP3 文件")
    parser.add_argument("--dec", type=Path, required=True, help="接收端译码文件")
    parser.add_argument("--metrics", type=Path, required=True, help="CSV 输出路径")
    args = parser.parse_args()
    try:
        output = args.metrics
        inputs = [v for k, v in vars(args).items() if k != "metrics" and isinstance(v, Path)]
        for path in inputs:
            check(path.resolve() != output.resolve(), "不可覆盖输入文件")
            if output.exists():
                check(not path.samefile(output), "输出与输入为同一个文件")
        main(args)
    except ValueError as error:
        parser.error(str(error))
    except OSError as error:
        print(error, file=sys.stderr)
        sys.exit(1)
