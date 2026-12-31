import csv
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parent / "modules"
ENC, DEC, MET = "rep3_encode", "rep3_decode", "channel_code_metrics"


class ChannelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d = Path(temp.name)
        self.raw, self.enc, self.rec, self.dec, self.out = (
            self.d / n for n in ["input.dat", "rep.enc", "rx.enc", "dec.bin", "result.csv"]
        )

    def cli(self, name, *args, status=0):
        r = subprocess.run([sys.executable, str(MOD / (name + ".py")), *map(str,args)],
                           capture_output=True)
        self.assertEqual(r.returncode, status, r.stderr)

    def metric(self, status=0):
        self.cli(MET, "--raw", self.raw, "--code", self.enc, "--dec", self.dec,
                 "--metrics", self.out, status=status)
        if status:
            return
        with self.out.open(encoding="utf-8", newline="") as f:
            rows=list(csv.reader(f))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0],["compression_ratio","BER","R_before","R_after"])
        return list(map(float,rows[1]))

    def fixed(self,raw,body,dec,n=8):
        self.raw.write_bytes(bytes([raw]))
        self.enc.write_bytes(struct.pack("<4sII",b"REP3",3,n)+bytes.fromhex(body))
        self.dec.write_bytes(bytes([dec]))

    def test_balanced(self):
        self.fixed(0x55,"1C 71 C7",0x55)
        self.assertEqual(self.metric(),[1/15,0,8,8/15])

    def test_zero(self):
        self.fixed(0,"00 00 00",0)
        self.assertEqual(self.metric(),[1/15,0,0,0])

    def test_all_ones(self):
        self.fixed(255,"ff ff ff",255)
        self.assertEqual(self.metric(),[1/15,0,0,0])

    def test_single_wrong_bit(self):
        self.fixed(0x55,"1C 71 C7",0xd5)
        self.assertEqual(self.metric(),[1/15,1/8,8,8/15])

    def test_partial_byte(self):
        self.fixed(0xa0,"e3 80",0x80,3)
        ratio,ber,before,after=self.metric()
        self.assertEqual([ratio,ber],[1/14,1/3])
        self.assertAlmostEqual(before,2.7548875021634687)
        self.assertAlmostEqual(after,2.7548875021634687/14)
        self.cli(ENC,"--in",self.raw,"--out",self.rec,"--valid-bits",3)
        self.assertEqual(self.rec.read_bytes(),self.enc.read_bytes())
        self.cli(DEC,"--in",self.rec,"--out",self.dec)
        self.assertEqual(self.dec.read_bytes(),b"\xa0")

    def test_bad_padding(self):
        self.fixed(0xa0,"e3 80",0xa1,3)
        self.metric(status=2)

    def test_bad_length(self):
        self.fixed(0x55,"1C 71 C7",0x55)
        self.dec.write_bytes(b"\x55\x00")
        self.metric(status=2)

    def test_wrong_code_file(self):
        self.fixed(0x55,"9C 71 C7",0x55)
        self.metric(status=2)

    def test_bad_header(self):
        self.enc.write_bytes(b"BAD!")
        self.cli(DEC,"--in",self.enc,"--out",self.dec,status=2)

    def test_protect_input(self):
        self.raw.write_bytes(b"\x55")
        self.cli(ENC,"--in",self.raw,"--out",self.raw,status=2)
        self.assertEqual(self.raw.read_bytes(),b"\x55")

    def test_help_and_io(self):
        for name in [ENC, DEC, MET]:
            self.cli(name,"--help")
        self.cli(ENC,"--in",self.raw,"--out",self.enc,status=1)

    def test_exhaustive(self):
        self.raw.write_bytes(bytes(range(256)))
        self.cli(ENC,"--in",self.raw,"--out",self.enc)
        s="".join(format(x,"03b") for x in (0,7,0,7,0,7,0,7))
        self.assertEqual(int(s,2),0x1c71c7)
        expected="".join(b*3 for x in range(256) for b in f"{x:08b}")
        self.assertEqual(self.enc.read_bytes()[12:],int(expected,2).to_bytes(768,"big"))
        self.cli(DEC,"--in",self.enc,"--out",self.dec)
        self.assertEqual(self.dec.read_bytes(),self.raw.read_bytes())

    def test_eight_majority_patterns(self):
        s="".join(f"{i:03b}" for i in range(8))
        self.rec.write_bytes(struct.pack("<4sII",b"REP3",3,8)+int(s,2).to_bytes(3,"big"))
        self.cli(DEC,"--in",self.rec,"--out",self.dec)
        self.assertEqual(self.dec.read_bytes(),b"\x17")


if __name__=="__main__":
    unittest.main(verbosity=2)

