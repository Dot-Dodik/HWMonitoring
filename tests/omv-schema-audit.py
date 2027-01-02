"""Hash a complete PostgreSQL schema-only dump, ignoring only pg_dump's nonce."""
import hashlib
import re
import sys
from pathlib import Path

HEADER = b"-- PostgreSQL database dump"
FOOTER = b"-- PostgreSQL database dump complete"
CONTROL = re.compile(rb"\\(restrict|unrestrict) ([A-Za-z0-9]+)")


def fingerprint(raw):
    lines = raw.splitlines(keepends=True)
    plain = [line.rstrip(b"\r\n") for line in lines]
    assert plain.count(HEADER) == 1 and plain.count(FOOTER) == 1, "incomplete schema dump"
    header, footer = plain.index(HEADER), plain.index(FOOTER)
    assert header < footer, "invalid schema dump boundaries"
    controls = [(i, CONTROL.fullmatch(line)) for i, line in enumerate(plain)
                if line.startswith((b"\\restrict", b"\\unrestrict"))]
    removed = set()
    if controls:
        assert len(controls) == 2 and all(match is not None for _, match in controls), "invalid pg_dump nonce controls"
        (begin, first), (end, last) = controls
        assert first.group(1) == b"restrict" and last.group(1) == b"unrestrict"
        assert first.group(2) == last.group(2), "pg_dump nonce mismatch"
        assert header < begin < footer < end
        # Do not strip arbitrary lines inside function bodies or DDL.
        assert all(not l or l.startswith(b"--") for l in plain[header+1:begin])
        assert all(not l or l.startswith(b"--") for l in plain[footer+1:end])
        removed = {begin, end}
    # Require meaningful schema, not an empty, partial or data-only output.
    ddl = b"".join(line for i,line in enumerate(lines) if i not in removed)
    for fragment in (b"CREATE TABLE public.", b"CREATE FUNCTION public.",
                     b"CREATE INDEX ", b"CREATE TRIGGER ", b"ALTER TABLE ",
                     b"REVOKE ALL ON FUNCTION "):
        assert fragment in ddl, "required schema object or ACL absent"
    return hashlib.sha256(ddl).hexdigest()


def self_test():
    base = (b"-- PostgreSQL database dump\n\n"
            b"CREATE TABLE public.fixture(id bigint);\n"
            b"CREATE FUNCTION public.f() RETURNS void LANGUAGE SQL AS 'SELECT';\n"
            b"CREATE INDEX fixture_idx ON public.fixture(id);\n"
            b"CREATE TRIGGER fixture_trigger AFTER INSERT ON public.fixture EXECUTE FUNCTION public.f();\n"
            b"ALTER TABLE public.fixture OWNER TO rustmon;\n"
            b"REVOKE ALL ON FUNCTION public.f() FROM PUBLIC;\n"
            b"-- PostgreSQL database dump complete\n")
    def wrapped(nonce):
        return base.replace(b"\n\n", b"\n\n\\restrict "+nonce+b"\n",1)+b"\\unrestrict "+nonce+b"\n"
    assert fingerprint(wrapped(b"Ab1")) == fingerprint(wrapped(b"Xy2")) == fingerprint(base)
    for old,new in ((b"bigint",b"integer"),(b"fixture_idx",b"new_idx"),
                    (b"OWNER TO rustmon",b"OWNER TO other"),
                    (b"FROM PUBLIC",b"FROM other"),
                    (b"LANGUAGE SQL",b"LANGUAGE plpgsql")):
        assert fingerprint(base.replace(old,new)) != fingerprint(base)
    for invalid in (base.replace(FOOTER,b""), base.replace(b"REVOKE ALL ON FUNCTION",b""),
                    wrapped(b"Ab1").replace(b"\\unrestrict Ab1",b"\\unrestrict Zz2"),
                    wrapped(b"Ab1").replace(b"\\restrict Ab1\n",b""),
                    wrapped(b"Ab1").replace(b"CREATE INDEX ",b"\\restrict More\nCREATE INDEX ")):
        try:
            fingerprint(invalid)
        except AssertionError:
            continue
        raise AssertionError("bad schema dump accepted")
    print("PASS schema fingerprint: nonce normalization, DDL/owner/ACL drift and truncated dump rejection")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    else:
        dump, = map(Path, sys.argv[1:])
        assert dump.is_file() and dump.stat().st_mode & 0o077 == 0, "private schema dump required"
        assert 0 < dump.stat().st_size <= 16*1024*1024, "schema dump size out of bound"
        print(fingerprint(dump.read_bytes()))
