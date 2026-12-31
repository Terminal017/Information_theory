import argparse
import sys
from pathlib import Path
from struct import unpack

HEADER = "<4sII"


def check(ok, message):
    if not ok:
        raise ValueError(message)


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


def decode(data):
    n, body = parse(data)
    result = bytearray((n + 7) // 8)
    for i in range(n):
        j = 3 * i
        votes = bit(body, j) + bit(body, j + 1) + bit(body, j + 2)
        if votes >= 2:
            result[i // 8] |= 1 << (7 - i % 8)
    return result


def main(a):
    result = decode(a.inp.read_bytes())
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="对三重复码进行多数表决译码。", allow_abbrev=False)
    parser.add_argument("--in", type=Path, dest="inp", required=True, help="收到的 REP3 文件")
    parser.add_argument("--out", type=Path, required=True, help="译码文件")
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
