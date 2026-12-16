"""Read and write XTrackCAD layout (.xtc) and parts library (.xtp) files.

A file is a list of records. A record is an unindented line that starts with an
uppercase word, plus the indented lines after it, up to a line starting with END.
Every record keeps its original text, so records we don't understand, or don't
change, are written back exactly as they were.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

TOKEN = re.compile(r'"(?:[^"]|"")*"|\S+')
FREE_TEXT = {"TITLE1", "TITLE2", "NOTE", "CONTENTS", "SUBCONTENTS"}
DECIMAL = re.compile(r"-?\d*\.\d+(?:[eE][-+]?\d+)?")


def tokens(line: str) -> list[str]:
    return TOKEN.findall(line)


def unquote(token: str) -> str:
    return token[1:-1].replace('""', '"') if token[:1] == '"' else token


def quote(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def num(value: float) -> str:
    text = f"{value:.6f}"
    return "0.000000" if text == "-0.000000" else text


@dataclass
class Record:
    kind: str                       # first word; "" for comments and blank lines
    lines: list[str] = field(default_factory=list)

    @property
    def head(self) -> list[str]:
        return tokens(self.lines[0])


@dataclass
class XtcFile:
    records: list[Record]
    newline: str = "\n"
    encoding: str = "utf-8"
    final_newline: bool = True

    @classmethod
    def parse(cls, data: bytes) -> "XtcFile":
        try:
            text, encoding = data.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            text, encoding = data.decode("latin-1"), "latin-1"
        # Only treat a file as CRLF when every line is; otherwise keep stray \r in the text.
        crlf = text.count("\r\n")
        newline = "\r\n" if crlf and crlf == text.count("\n") else "\n"
        lines = text.split(newline)
        final = lines[-1] == ""
        if final:
            lines.pop()
        return cls(list(cls._records(lines)), newline, encoding, final)

    @staticmethod
    def _records(lines):
        i = 0
        while i < len(lines):
            line = lines[i]
            i += 1
            m = re.match(r"[A-Z][A-Z0-9_$]*", line)
            if not m:
                yield Record("", [line])
                continue
            rec = Record(m.group(), [line])
            if rec.kind == "NOTE":
                # Old files put the text on the following lines, up to an END line.
                if not line.rstrip().endswith('"'):
                    while i < len(lines):
                        rec.lines.append(lines[i])
                        i += 1
                        if rec.lines[-1].strip() in ("END", "END$NOTE"):
                            break
            elif not rec.kind.startswith("END"):
                depth = 0
                while i < len(lines) and lines[i][:1] in (" ", "\t"):
                    rec.lines.append(lines[i])
                    i += 1
                    word = lines[i - 1].split()[:1]
                    if word == ["SUBSEGS"]:
                        depth += 1
                    elif word == ["SUBSEND"]:
                        depth -= 1
                    elif depth <= 0 and word and word[0] in ("END", "END$SEGS"):
                        break
            yield rec

    @classmethod
    def read(cls, path) -> "XtcFile":
        return cls.parse(Path(path).read_bytes())

    def dump(self) -> bytes:
        text = self.newline.join(line for r in self.records for line in r.lines)
        return (text + (self.newline if self.final_newline else "")).encode(self.encoding)

    def find(self, kind: str) -> Record | None:
        return next((r for r in self.records if r.kind == kind), None)

    def value(self, kind: str) -> str:
        rec = self.find(kind)
        return rec.lines[0][len(kind):].strip() if rec else ""


def reformatted(doc: XtcFile) -> XtcFile:
    """Rebuild every data line from its parsed tokens, so that a round trip tests the
    parser rather than the saved text. Decimals come out with six places."""
    def rebuild(line):
        indent = line[:len(line) - len(line.lstrip())]
        out = []
        for t in tokens(line):
            if DECIMAL.fullmatch(t):
                t = num(float(t))
            elif len(t) > 1 and t[0] == t[-1] == '"':
                t = quote(unquote(t))
            out.append(t)
        return indent + " ".join(out)

    records = [Record(r.kind, list(r.lines) if r.kind in FREE_TEXT or not r.kind
                      else [rebuild(x) for x in r.lines]) for r in doc.records]
    return XtcFile(records, doc.newline, doc.encoding, doc.final_newline)
