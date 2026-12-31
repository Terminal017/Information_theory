import argparse
import sys
from pathlib import Path
from struct import pack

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


def encode(raw, n):
    validate(raw, n)
    body = bytearray((3 * n + 7) // 8)
    for i in range(n):
        if bit(raw, i):
            for j in range(3 * i, 3 * i + 3):
                body[j // 8] |= 1 << (7 - j % 8)
    return pack(HEADER, b"REP3", 3, n) + body


def main(a):
    raw = a.inp.read_bytes()
    n = 8 * len(raw) if a.valid_bits is None else a.valid_bits
    result = encode(raw, n)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="将打包比特流编码为三重复码。", allow_abbrev=False)
    parser.add_argument("--in", type=Path, dest="inp", required=True, help="输入文件")
    parser.add_argument("--valid-bits", type=int, required=False, help="有效位数，默认整字节")
    parser.add_argument("--out", type=Path, required=True, help="REP3 编码文件")
    args = parser.parse_args()
    try:
        output = args.out
        inputs = [v for k, v in vars(args).items() if k != "out" and isinstance(v, Path)]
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
