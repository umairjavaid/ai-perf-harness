"""Which files a short piece of Python (`python3 -c`, a here-document) writes or removes.

The gates used to take every quoted word of such code for a file it writes, so a snippet that corrects the recipe was refused because
the recipe names the program. This reads the code instead. It answers only when it understands every call: plain file access with
paths that are spelled out, and a short list of calls that touch no file. For anything else it returns None, and the caller falls
back to taking every quoted word.
"""
from __future__ import annotations

import ast
import os

MODULES = {"json", "os", "os.path", "re", "sys", "pathlib", "shutil", "math", "textwrap", "io"}
PLAIN = {"print", "len", "str", "int", "float", "bool", "dict", "list", "set", "tuple", "sorted", "range", "enumerate", "zip", "min", "max", "sum",
         "isinstance", "repr", "any", "all", "round", "abs"}
# Methods of texts, lists, dicts and open files, and functions of the modules above, that name no file of their own.
METHODS = {"get", "items", "keys", "values", "update", "pop", "setdefault", "append", "extend", "insert", "sort", "index", "count", "split", "strip", "rstrip",
           "lstrip", "join", "format", "startswith", "endswith", "splitlines", "lower", "upper", "read", "readlines", "readline", "write", "writelines",
           "close", "flush", "seek", "read_text", "read_bytes", "exists", "is_file", "is_dir", "loads", "load", "dumps", "dump", "sub", "search", "match",
           "findall", "compile", "group", "dedent", "exit", "getcwd", "isfile", "isdir", "encode", "decode", "copy"}
MANY = 50  # values one name may stand for


class Unclear(Exception):
    pass


class _Reader:
    def __init__(self, tree: ast.AST):
        self.modules: dict[str, str] = {}   # name in the code -> module
        self.path_names: set[str] = set()   # what `Path` is called
        self.bound: dict[str, list] = {}    # name -> expressions it was given, None for one that is not spelled out
        self.writes: list[str] = []
        self.removes: list[str] = []
        self.used: set[int] = set()         # nodes that are the function of a call
        nodes = list(ast.walk(tree))
        for n in nodes:
            self._bind(n)
        for n in nodes:
            if isinstance(n, ast.Call):
                self.used.add(id(n.func))
                self._call(n)
        for n in nodes:  # a file function that is passed on or renamed could be called anywhere
            if id(n) not in self.used and (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in self.bound
                                           and n.id not in self.modules and n.id not in PLAIN and n.id not in self.path_names):
                raise Unclear(n.id)
            if isinstance(n, ast.Attribute) and id(n) not in self.used and self._module(n.value) and (self._module(n.value), n.attr) not in (
                    ("os", "path"), ("os", "environ"), ("os", "sep"), ("sys", "argv"), ("sys", "stdin"), ("sys", "stdout"), ("sys", "stderr"), ("re", "M"), ("re", "S")):
                raise Unclear(n.attr)

    def _bind(self, n) -> None:
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name not in MODULES or a.name == "os.path" and a.asname:
                    raise Unclear(a.name)
                self.modules[a.asname or a.name.split(".")[0]] = a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom):
            if n.module != "pathlib" or [a.name for a in n.names] != ["Path"]:
                raise Unclear(str(n.module))
            self.path_names.add(n.names[0].asname or "Path")
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                self._name(t, n.value)
        elif isinstance(n, (ast.For, ast.comprehension)):
            over = n.iter.elts if isinstance(n.iter, (ast.List, ast.Tuple, ast.Set)) else [None]
            for x in over or [None]:
                self._name(n.target, x)
        elif isinstance(n, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr)):
            self._name(n.target, None)
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            self._name(n.optional_vars, None)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            self.bound.setdefault(n.name, []).append(None)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.Global, ast.Nonlocal, ast.Delete, ast.Await)) \
                or type(n).__name__ in ("Match", "TryStar"):
            raise Unclear(type(n).__name__)

    def _name(self, target, value) -> None:
        if isinstance(target, ast.Name):
            self.bound.setdefault(target.id, []).append(value)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for t in target.elts:
                self._name(t.value if isinstance(t, ast.Starred) else t, None)
        elif isinstance(target, ast.Attribute):
            raise Unclear(target.attr)  # `json.dump = ...`

    def _module(self, n) -> str | None:
        if isinstance(n, ast.Name) and n.id not in self.bound:
            return self.modules.get(n.id)
        return "os.path" if isinstance(n, ast.Attribute) and n.attr == "path" and self._module(n.value) == "os" else None

    def _paths(self, n, depth: int = 0) -> list[str]:
        """Every path this expression can stand for."""
        if n is None or depth > 8:
            raise Unclear("a path that is not spelled out")
        again = lambda x: self._paths(x, depth + 1)  # noqa: E731
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            return [n.value]
        if isinstance(n, ast.Name) and n.id in self.bound and n.id not in self.modules and n.id not in self.path_names:
            return self._few([p for x in self.bound[n.id] for p in again(x)])
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Div, ast.Add)):
            glue = os.path.join if isinstance(n.op, ast.Div) else "{}{}".format
            return self._few([glue(a, b) for a in again(n.left) for b in again(n.right)])
        if isinstance(n, ast.JoinedStr):
            out = [""]
            for part in n.values:
                if isinstance(part, ast.FormattedValue) and (part.format_spec or part.conversion != -1):
                    raise Unclear("a formatted path")
                out = self._few([a + b for a in out for b in again(part.value if isinstance(part, ast.FormattedValue) else part)])
            return out
        if isinstance(n, ast.Call) and n.args and not n.keywords:
            f = n.func
            joins = self._is_path(f) or isinstance(f, ast.Attribute) and f.attr == "join" and self._module(f.value) == "os.path"
            if joins or isinstance(f, ast.Name) and f.id == "str" and "str" not in self.bound and len(n.args) == 1:
                out = again(n.args[0])
                for x in n.args[1:]:
                    out = self._few([os.path.join(a, b) for a in out for b in again(x)])
                return out
        raise Unclear("a path that is not spelled out")

    @staticmethod
    def _few(xs: list) -> list:
        if len(xs) > MANY:
            raise Unclear("too many paths")
        return xs

    def _is_path(self, f) -> bool:
        return isinstance(f, ast.Name) and f.id in self.path_names and f.id not in self.bound \
            or isinstance(f, ast.Attribute) and f.attr == "Path" and self._module(f.value) == "pathlib"

    def _open(self, n: ast.Call, path, mode_at: int) -> None:
        if any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None or k.arg in ("file", "opener") for k in n.keywords):
            raise Unclear("open")
        mode = n.args[mode_at] if len(n.args) > mode_at else next((k.value for k in n.keywords if k.arg == "mode"), None)
        if mode is not None and not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)):
            raise Unclear("the mode of open")
        if mode is not None and set(mode.value) & set("wax+"):
            self.writes += self._paths(path)

    def _call(self, n: ast.Call) -> None:
        f = n.func
        if self._is_path(f):
            return
        if isinstance(f, ast.Name):
            if f.id in self.bound or f.id in self.modules:
                raise Unclear(f.id)
            if f.id == "open" and n.args:
                return self._open(n, n.args[0], 1)
            if f.id not in PLAIN:
                raise Unclear(f.id)
            return
        if not isinstance(f, ast.Attribute):
            raise Unclear("a call of a value")
        at, name = self._module(f.value), f.attr
        plain = not n.keywords and not any(isinstance(a, ast.Starred) for a in n.args)
        if at == "io" and name == "open" and n.args:
            self._open(n, n.args[0], 1)
        elif at == "os" and name in ("remove", "unlink") and plain and len(n.args) == 1 or at == "shutil" and name == "rmtree" and n.args:
            self.removes += self._paths(n.args[0])
        elif at == "os" and name in ("rename", "replace") and plain and len(n.args) == 2 or at == "shutil" and name == "move" and plain and len(n.args) == 2:
            self.removes += self._paths(n.args[0])
            self.writes += self._into(self._paths(n.args[0]), self._paths(n.args[1]))
        elif at == "shutil" and name in ("copy", "copy2", "copyfile") and plain and len(n.args) == 2:
            self.writes += self._into(self._paths(n.args[0]), self._paths(n.args[1]))
        elif at == "os" and name == "makedirs" and n.args:
            pass  # an empty folder changes no program
        elif at is not None:
            if name not in METHODS | {"join", "basename", "dirname", "abspath"} or at == "shutil" or at == "os" and name not in ("getcwd",):
                raise Unclear(name)
        elif name == "open":
            self._open(n, f.value, 0)
        elif name in ("write_text", "write_bytes", "touch"):
            self.writes += self._paths(f.value)
        elif name == "unlink":
            self.removes += self._paths(f.value)
        elif name == "rename" or name == "replace" and len(n.args) == 1:
            if not plain or len(n.args) != 1:
                raise Unclear(name)
            self.removes += self._paths(f.value)
            self.writes += self._into(self._paths(f.value), self._paths(n.args[0]))
        elif name == "mkdir" or name == "remove" or name == "replace" and len(n.args) >= 2 and plain:
            pass  # a list's remove and a text's replace; Path has neither with these arguments
        elif name not in METHODS:
            raise Unclear(name)

    @staticmethod
    def _into(sources: list[str], dests: list[str]) -> list[str]:
        """The target, and the file that appears in it when it is a folder."""
        return dests + [os.path.join(d, os.path.basename(s.rstrip("/"))) for d in dests for s in sources]


def targets(code: str) -> tuple[list[str], list[str]] | None:
    """(written, removed) paths, or None when the code is not understood as a whole."""
    if "$" in code or "`" in code:  # the shell may put other text there
        return None
    try:
        r = _Reader(ast.parse(code))
    except (Unclear, SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    return r.writes, r.removes
