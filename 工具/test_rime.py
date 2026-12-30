#!/usr/bin/env python3
"""在临时目录部署徐码，用已安装的小狼毫 DLL 实测候选（不启动桌面输入法）。

    python 工具/test_rime.py --check-punctuation
    python 工具/test_rime.py --overlay Rime --check-collisions Rime/lua/xuma_press_collisions.lua --matrix
    python 工具/test_rime.py --overlay Rime --option xuma_postpone_full_code=1 aj gok gokl
    python 工具/test_rime.py --select 'aj=「' --select 'qwu=々'

仅复制用户方案、Lua 和 OpenCC 资源，不复制用户词频、历史或已部署文件。
--overlay 目录按 Rime 用户目录的相对路径覆盖到测试副本；也可重复传入多个目录。
"""

import argparse
from collections import Counter
from contextlib import contextmanager
import ctypes as C
from itertools import product
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
from collision_map import read_rules


PUNCTUATION = {
    "aj": ("「", "」"), "ak": ("『", "』"),
    "ah": ("“", "”"), "ai": ("‘", "’"), "al": ("〔〕", "〔", "〕"),
    "mm": ("：", "《》"), "sm": ("《", "》"),
    "gg": ("！",), "ww": ("？",), "pp": ("——",),
    "sl": ("……",), "yh": ("×",), "qz": ("□",),
    "dz": ("〻", "々"), "qwu": ("々",), "yy": ("·",), "zj": ("§",),
    "nn": ("、",), "oo": ("，",), "jj": ("。",), "dl": ("\u3000",),
}

OPTIONS = (
    "yuhao_char_only", "yuhao_char_first", "cjk",
    "xuma_press_collision", "xuma_press_single_first", "xuma_postpone_full_code", "forfudan_single_char_only_for_full_code",
    "yuhao_autocompletion_filter", "traditionalization", "simplification", "chaifen", "xuma_press_unique_commit",
)

SCHEMA = "xuma_forfudan"
DLL = Path(r"C:\Program Files\Rime\weasel-0.17.4\rime.dll")
COLLISION_OPTION = "xuma_press_collision"
SHORT_OPTION = "xuma_press_single_first"
UNIQUE_OPTION = "xuma_press_unique_commit"
MATRIX = {
    "常用字过滤": {"yuhao_char_first": False, "yuhao_char_only": True},
    "全字集原排序": {"yuhao_char_first": False, "cjk": True},
    "精确匹配": {"yuhao_autocompletion_filter": True},
    "四码屏蔽词语": {"forfudan_single_char_only_for_full_code": True},
    "上游全码后置": {"xuma_postpone_full_code": True},
    "简转繁": {"traditionalization": True},
    "繁转简": {"simplification": True},
    "不显示拆分": {"chaifen": False},
}

I = C.c_int
S = C.c_size_t
P = C.c_char_p
V = C.c_void_p


class Sized(C.Structure):
    def __init__(self):
        super().__init__()
        self.data_size = C.sizeof(type(self)) - C.sizeof(I)


class Traits(Sized):
    _fields_ = [
        ("data_size", I), ("shared_data_dir", P), ("user_data_dir", P),
        ("distribution_name", P), ("distribution_code_name", P),
        ("distribution_version", P), ("app_name", P), ("modules", C.POINTER(P)),
        ("min_log_level", I), ("log_dir", P), ("prebuilt_data_dir", P), ("staging_dir", P),
    ]


class Candidate(C.Structure):
    _fields_ = [("text", P), ("comment", P), ("reserved", V)]


class Iterator(C.Structure):
    _fields_ = [("ptr", V), ("index", I), ("candidate", Candidate)]


class Composition(C.Structure):
    _fields_ = [("length", I), ("cursor_pos", I), ("sel_start", I), ("sel_end", I), ("preedit", P)]


class Menu(C.Structure):
    _fields_ = [
        ("page_size", I), ("page_no", I), ("is_last_page", I),
        ("highlighted_candidate_index", I), ("num_candidates", I),
        ("candidates", C.POINTER(Candidate)), ("select_keys", P),
    ]


class Context(Sized):
    _fields_ = [
        ("data_size", I), ("composition", Composition), ("menu", Menu),
        ("commit_text_preview", P), ("select_labels", C.POINTER(P)),
    ]


class Commit(Sized):
    _fields_ = [("data_size", I), ("text", P)]


class Config(C.Structure):
    _fields_ = [("ptr", V)]


class Api(C.Structure):
    # Prefix of RimeApi in rime_api.h; not all members are also DLL exports.
    _fields_ = [
        ("data_size", I), ("_through_config_begin_list", V * 69),
        ("get_input", V), ("get_caret_pos", V), ("select_candidate", V), ("get_version", V),
    ]


def read_utf8(value):
    return value.decode("utf-8") if value is not None else None


class Rime:
    """librime C API (rime_api.h), with one session at a time per process."""

    def __init__(self, dll):
        self.dll = C.CDLL(str(dll))
        self.session = 0
        for name, result, args in (
            ("Setup", None, (C.POINTER(Traits),)),
            ("DeployerInitialize", None, (C.POINTER(Traits),)),
            ("DeployWorkspace", I, ()),
            ("Initialize", None, (C.POINTER(Traits),)),
            ("Finalize", None, ()),
            ("CreateSession", S, ()),
            ("DestroySession", I, (S,)),
            ("SelectSchema", I, (S, P)),
            ("SetOption", None, (S, P, I)),
            ("GetOption", I, (S, P)),
            ("ClearComposition", None, (S,)),
            ("ProcessKey", I, (S, I, I)),
            ("SimulateKeySequence", I, (S, P)),
            ("GetContext", I, (S, C.POINTER(Context))),
            ("FreeContext", I, (C.POINTER(Context),)),
            ("GetCommit", I, (S, C.POINTER(Commit))),
            ("FreeCommit", I, (C.POINTER(Commit),)),
            ("CandidateListBegin", I, (S, C.POINTER(Iterator))),
            ("CandidateListNext", I, (C.POINTER(Iterator),)),
            ("CandidateListEnd", None, (C.POINTER(Iterator),)),
            ("SchemaOpen", I, (P, C.POINTER(Config))),
            ("ConfigGetString", I, (C.POINTER(Config), P, V, S)),
            ("ConfigClose", I, (C.POINTER(Config),)),
        ):
            function = getattr(self.dll, "Rime" + name)
            function.restype, function.argtypes = result, args
            setattr(self, name, function)
        self.dll.rime_get_api.restype = C.POINTER(Api)
        self.dll.rime_get_api.argtypes = ()
        api = self.dll.rime_get_api().contents
        if api.data_size + C.sizeof(I) < C.sizeof(Api) or not api.get_input or not api.get_version:
            raise RuntimeError("此 librime 未提供所需的会话 API")
        self.GetInput = C.CFUNCTYPE(P, S)(api.get_input)
        self.GetVersion = C.CFUNCTYPE(P)(api.get_version)

    @contextmanager
    def open(self, shared, user, schema):
        traits = Traits()
        traits.shared_data_dir = str(shared).encode("utf-8")
        traits.user_data_dir = str(user).encode("utf-8")
        traits.distribution_name = b"xuma-press test"
        traits.distribution_code_name = b"xuma-press-test"
        traits.distribution_version = b"1"
        traits.app_name = b"rime.xuma-press-test"
        traits.modules = (P * 4)(b"default", b"deployer", b"lua", None)
        traits.min_log_level = 2
        traits.log_dir = b""  # diagnostics to stderr, not the normal Rime log directory
        self.Setup(C.byref(traits))
        try:
            self.DeployerInitialize(C.byref(traits))
            if not self.DeployWorkspace() or not (user / "build" / f"{schema}.schema.yaml").is_file():
                raise RuntimeError(f"无法在临时目录部署方案 {schema}")
            self.Initialize(C.byref(traits))
            self.session = self.CreateSession()
            if not self.session or not self.SelectSchema(self.session, schema.encode("utf-8")):
                raise RuntimeError(f"无法创建 {schema} 会话")
            yield self
        finally:
            if self.session:
                self.DestroySession(self.session)
                self.session = 0
            self.Finalize()

    def filters(self, schema):
        config = Config()
        if not self.SchemaOpen(schema.encode("utf-8"), C.byref(config)):
            raise RuntimeError(f"无法读取已部署的 {schema} 方案")
        try:
            values, dest = [], C.create_string_buffer(256)
            while self.ConfigGetString(
                C.byref(config), f"engine/filters/@{len(values)}".encode(), dest, C.sizeof(dest)
            ):
                values.append(read_utf8(dest.value))
            return values
        finally:
            self.ConfigClose(C.byref(config))

    def option(self, name, value=None):
        name = name.encode("utf-8")
        if value is not None:
            self.SetOption(self.session, name, value)
        return bool(self.GetOption(self.session, name))

    def commit(self):
        obj = Commit()
        if not self.GetCommit(self.session, C.byref(obj)):
            return None
        try:
            return read_utf8(obj.text)
        finally:
            self.FreeCommit(C.byref(obj))

    def type_code(self, code):
        self.ClearComposition(self.session)
        self.commit()
        if not self.SimulateKeySequence(self.session, code.encode("ascii")):
            raise RuntimeError(f"无法解析按键序列 {code!r}")
        return self.commit()

    def candidates(self, limit):
        output = []
        cursor = Iterator()
        if self.CandidateListBegin(self.session, C.byref(cursor)):
            try:
                while (not limit or len(output) < limit) and self.CandidateListNext(C.byref(cursor)):
                    output.append(read_utf8(cursor.candidate.text))
            finally:
                self.CandidateListEnd(C.byref(cursor))
        return output

    def probe(self, code, limit=0):
        commit = self.type_code(code)
        return {
            "input": read_utf8(self.GetInput(self.session)),
            "auto_commit": commit,
            "candidates": self.candidates(limit),
        }

    def page(self):
        obj = Context()
        if not self.GetContext(self.session, C.byref(obj)):
            raise RuntimeError("无法读取 Rime 候选页")
        try:
            return obj.menu.page_size, obj.menu.page_no, read_utf8(obj.menu.select_keys) or "1234567890"
        finally:
            self.FreeContext(C.byref(obj))

    def select(self, code, target):
        probe = self.probe(code)
        if probe["auto_commit"] == target:
            return {"rank": None, "keys": "（自动）", "commit": target}
        candidates = probe["candidates"]
        if target not in candidates:
            return {"rank": None, "keys": None, "commit": None}
        rank = candidates.index(target)
        page_size, page_no, select_keys = self.page()
        target_page, page_index = divmod(rank, page_size)
        for _ in range(target_page):
            self.ProcessKey(self.session, ord("]"), 0)
        _, current_page, _ = self.page()
        if page_no != 0 or current_page != target_page:
            raise RuntimeError(f"{code}: 无法从第 1 页按 ] 切到第 {target_page + 1} 页")
        shortcuts = {
            0: (0x20, "空格"), 1: (0x3B, ";"), 2: (0x27, "'"), 3: (0xFF09, "Tab"),
        }
        if page_index in shortcuts:
            key, friendly = shortcuts[page_index]
        else:
            friendly = select_keys[page_index]
            key = ord(friendly)
        self.ProcessKey(self.session, key, 0)
        return {"rank": rank + 1, "keys": "]" * target_page + friendly, "commit": self.commit()}


def copy_source(source, target):
    """Copy only deployable sources; never copy any live databases or old builds."""
    for item in source.iterdir():
        if item.is_file() and (item.name == "rime.lua" or item.suffix == ".yaml"):
            if item.name not in {"installation.yaml", "user.yaml"}:
                shutil.copy2(item, target / item.name)
        elif item.is_dir() and item.name in {"lua", "opencc"}:
            shutil.copytree(item, target / item.name, dirs_exist_ok=True)


@contextmanager
def isolated_rime(dll, source, overlays=(), schema=SCHEMA):
    with tempfile.TemporaryDirectory(prefix="xuma-press-rime-") as temp:
        temp = Path(temp)
        shared, user = temp / "shared", temp / "user"
        shutil.copytree(dll.parent / "data", shared, ignore=shutil.ignore_patterns("preview"))
        user.mkdir()
        copy_source(source, user)
        for overlay in overlays:
            copy_source(overlay, user)
        with Rime(dll).open(shared, user, schema) as engine:
            yield engine


def parse_option(text):
    name, sep, value = text.partition("=")
    if not name or not sep or value not in {"0", "1"}:
        raise argparse.ArgumentTypeError("开关格式应为 名称=0 或 名称=1")
    return name, int(value)


def parse_selection(text):
    code, sep, target = text.partition("=")
    if not code or not sep or not target:
        raise argparse.ArgumentTypeError("选重格式应为 编码=候选文字")
    return code, target


def first(snapshot):
    return snapshot["auto_commit"] or next(iter(snapshot["candidates"]), None)


def check_collisions(rime, rules, matrix):
    """Compare complete candidate streams with the overlay enabled and disabled."""
    profiles = {"默认": {}, **(MATRIX if matrix else {})}
    codes = tuple(dict.fromkeys(code for full in rules for code in (full[:3], full)))
    checks = {}
    for profile, options in profiles.items():
        previous = {name: rime.option(name) for name in (*options, COLLISION_OPTION)}
        for name, value in options.items():
            rime.option(name, value)
        rime.option(COLLISION_OPTION, False)
        off = {code: rime.probe(code) for code in codes}
        rime.option(COLLISION_OPTION, True)
        on = {code: rime.probe(code) for code in codes}
        counts = {
            "rules": len(rules), "short_first_is_high": 0,
            "full_first_is_high_when_disabled": 0, "full_first_is_next_when_enabled": 0,
            "unchanged_full": 0, "selected_both": None if options else 0, "failures": {},
        }
        for full, (high, *promoted) in rules.items():
            short = full[:3]
            short_high = first(on[short]) == high
            full_high = first(off[full]) == high
            full_next = on[full]["candidates"][:len(promoted)] == promoted
            counts["short_first_is_high"] += short_high
            counts["full_first_is_high_when_disabled"] += full_high
            counts["full_first_is_next_when_enabled"] += full_next
            counts["unchanged_full"] += off[full] == on[full]
            errors = []
            if on[short] != off[short]:
                errors.append("三码候选流改变")
            off_list, on_list = off[full]["candidates"], on[full]["candidates"]
            if off[full]["auto_commit"] != on[full]["auto_commit"]:
                errors.append("四码自动上屏结果改变")
            if options.get("traditionalization") or options.get("simplification"):
                # OpenCC may expand one moved candidate into multiple forms or merge equivalent forms.
                order_ok = set(off_list) == set(on_list)
            elif off_list == on_list and not full_high:
                order_ok = True
            else:
                order_ok = on_list == promoted + [ch for ch in off_list if ch not in promoted]
            if not order_ok:
                errors.append("候选丢失或改变了非指定候选的顺序")
            require_literal_first = not (
                options.get("traditionalization") or options.get("simplification") or options.get("xuma_postpone_full_code")
            )
            if require_literal_first:
                if not short_high or not full_high or not full_next:
                    errors.append("三码/四码首选不符合规则")
            if not options:
                want = [*promoted, high]
                picked = [rime.select(full, text) for text in want]
                if [item["commit"] for item in picked] != want:
                    errors.append(f"键选失败：{picked}")
                else:
                    counts["selected_both"] += 1
            if errors:
                counts["failures"][full] = {
                    "expected": [high, *promoted], "message": errors,
                    "short_first": first(on[short]), "off_first": first(off[full]), "on_first": first(on[full]),
                }
        checks[profile] = counts
        for name, value in previous.items():
            rime.option(name, value)
    return checks


def check_short_order(rime, scan):
    pages = {
        'zds': '汜 涌 诵 湧 记得', 'hco': '茹 茄', 'frj': '斩 轨 堑 匠 蜇',
        'zdsy': '涌 诵', 'hcov': '茄 茹 𬞎', 'frjc': '轨 堑 斩 娎',
        'zdsk': '记得', 'hcoo': '药品', 'frja': '逝去',
    }
    keys = {
        'zds1': '汜', 'zds2': '涌', 'zds3': '诵', 'hco1': '茹', 'hco2': '茄',
        'frj1': '斩', 'frj2': '轨', 'frj3': '堑',
        'fbu2': '韦', 'bas2': '隶', 'zeu2': '汁', 'iov2': '杏', 'syu2': '肪',
    }
    result = {"default_enabled": rime.option(SHORT_OPTION), "changes": 0, "codes": 0, "failures": {}}
    failures = result["failures"]
    for code, expected in pages.items():
        expected = expected.split()
        actual = rime.probe(code, len(expected))
        if (actual['candidates'] or [actual['auto_commit']])[:len(expected)] != expected:
            failures[code] = actual
    for code, expected in keys.items():
        actual = rime.probe(code)
        if actual['input'] or actual['auto_commit'] != expected:
            failures[code] = actual
    codes = pages
    if scan:
        codes = map(''.join, product('abcdefghijklmnopqrstuvwxyz', repeat=3))
    for code in codes:
        rime.option(SHORT_OPTION, False)
        off = rime.probe(code)
        rime.option(SHORT_OPTION, True)
        on = rime.probe(code)
        result['codes'] += 1
        result['changes'] += off != on
        if (Counter(off['candidates']) != Counter(on['candidates']) or off['input'] != on['input']
                or off['auto_commit'] != on['auto_commit'] or (len(code) == 4 and off != on)):
            failures[code] = {'关闭': off, '开启': on}
    rime.option('yuhao_autocompletion_filter', True)
    for code, first_char, excluded in [('zds', '汜', '涌诵'), ('hco', '茹', '茄'), ('frj', '斩', '轨堑')]:
        actual = rime.probe(code)
        if first(actual) != first_char or any(ch in actual['candidates'] for ch in excluded):
            failures[code + '/精确匹配'] = actual
    rime.option('yuhao_autocompletion_filter', False)
    return result


def check_full_commit(rime):
    """Distinguish the fourth keystroke from explicit selection, punctuation and top-commit."""
    enabled = rime.option(UNIQUE_OPTION)
    result = {"default_enabled": enabled, "failures": {}}
    cases = {
        "u": (None, "u", "的"),
        "uswb ": ("的", "", None),
        "uswb.": ("的。", "", None),
        "uswb,": ("的，", "", None),
        "uswbu": ("的", "u", "的"),
        "gokl": (None, "gokl", "融"),
        "gokl.": ("融。", "", None),
        "goklu": ("融", "u", "的"),
        "gokl{semicolon}": ("副", "", None),
    }
    for on in (False, True):
        rime.option(UNIQUE_OPTION, on)
        expected = {**cases, "uswb": ("的", "", None) if on else (None, "uswb", "的"),
                    "pftz": ("我们", "", None) if on else (None, "pftz", "我们")}
        if not on:
            expected["uswb{BackSpace}"] = (None, "usw", "的")
            expected["uswb1"] = ("的", "", None)
        for keys, want in expected.items():
            actual = rime.probe(keys, 1)
            got = actual["auto_commit"], actual["input"], next(iter(actual["candidates"]), None)
            if got != want:
                result["failures"][f"{int(on)}:{keys}"] = {"expected": want, "actual": got}
    rime.option(UNIQUE_OPTION, enabled)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("codes", nargs="*", help="要探测的按键序列；不指定则实测标点编码")
    parser.add_argument("--dll", type=Path, default=DLL)
    parser.add_argument("--rime-dir", type=Path, default=Path(os.environ.get("APPDATA", "")) / "Rime")
    parser.add_argument("--overlay", type=Path, action="append", default=[])
    parser.add_argument("--schema", default=SCHEMA)
    parser.add_argument("--option", type=parse_option, action="append", default=[])
    parser.add_argument("--select", type=parse_selection, action="append", default=[])
    parser.add_argument("--check-punctuation", action="store_true", help="验证所有标点的实际提交和默认候选位次")
    parser.add_argument("--check-collisions", type=Path, metavar="LUA", help="校验生成的四码碰撞规则表")
    parser.add_argument("--matrix", action="store_true", help="额外核对常用字、繁简、后置等方案开关")
    parser.add_argument("--check-short-order", action="store_true", help="核对三码顺序和数字键实际提交")
    parser.add_argument("--scan-short-order", action="store_true", help="同时遍历全部三码，核对重排不增删候选")
    parser.add_argument("--check-full-commit", action="store_true", help="核对四码上屏开关、标点与顶屏")
    parser.add_argument("--limit", type=int, default=12, help="输出前 N 个候选，0 表示输出全部")
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit 不能是负数")
    if args.matrix and not args.check_collisions:
        parser.error("--matrix 需要 --check-collisions")
    if args.check_collisions and args.option:
        parser.error("--check-collisions 会测试方案默认开关，不与 --option 同时使用")
    if (args.check_short_order or args.scan_short_order) and args.option:
        parser.error("三码排序测试使用默认开关，不与 --option 同时使用")
    if args.check_full_commit and args.option:
        parser.error("四码上屏测试使用默认开关，不与 --option 同时使用")
    if not args.dll.is_file() or not args.rime_dir.is_dir():
        parser.error("请通过 --dll 与 --rime-dir 指定已安装的小狼毫 DLL 与 Rime 用户方案目录")
    sys.stdout.reconfigure(encoding="utf-8")
    result, failed = {}, False
    with isolated_rime(args.dll.resolve(), args.rime_dir.resolve(), args.overlay, args.schema) as rime:
        result["librime_version"] = read_utf8(rime.GetVersion())
        for name, value in args.option:
            rime.option(name, value)
        result["options"] = {name: rime.option(name) for name in dict.fromkeys((*OPTIONS, *dict(args.option)))}
        filters = result["filters"] = rime.filters(args.schema)
        if args.check_collisions:
            rules = read_rules(args.check_collisions)
            result["collision_checks"] = checks = check_collisions(rime, rules, args.matrix)
            failed |= any(profile["failures"] for profile in checks.values())
            required = ("lua_filter@yuhao_char_only", "lua_filter@*xuma_press", "simplifier@traditionalize")
            result["overlay_default_enabled"] = result["options"][COLLISION_OPTION]
            result["overlay_filter_in_order"] = all(name in filters for name in required) and (
                [filters.index(name) for name in required] == sorted(filters.index(name) for name in required)
            )
            failed |= not (result["overlay_default_enabled"] and result["overlay_filter_in_order"])
        if args.check_short_order or args.scan_short_order:
            result["short_order"] = short = check_short_order(rime, args.scan_short_order)
            failed |= not short["default_enabled"] or bool(short["failures"])
        if args.check_full_commit:
            result["full_commit"] = full_commit = check_full_commit(rime)
            failed |= full_commit["default_enabled"] or bool(full_commit["failures"])
        probes = result["probes"] = {}
        for code in args.codes or PUNCTUATION:
            marks = PUNCTUATION.get(code)
            snapshot = probes[code] = rime.probe(code, 0 if marks else args.limit)
            candidates = snapshot["candidates"]
            if marks:
                positions = {}
                for i, candidate in enumerate(candidates, 1):
                    positions.setdefault(candidate, i)
                snapshot["ranks"] = {mark: positions.get(mark) for mark in marks}
                if args.limit:
                    snapshot["candidates"] = candidates[:args.limit]
        selections = result["selections"] = []
        targets = [(code, mark) for code, marks in PUNCTUATION.items() for mark in marks] if args.check_punctuation else []
        for code, target in dict.fromkeys([*targets, *args.select]):
            selection = rime.select(code, target)
            if args.check_punctuation and not args.option and (code, target) in targets:
                base_rank = {"al": 1, "dl": 1, "zj": 3}.get(code, 2)
                selection["expected_rank"] = base_rank + PUNCTUATION[code].index(target)
                failed |= selection["rank"] != selection["expected_rank"]
            selections.append({"code": code, "target": target, **selection})
            failed |= selection["commit"] != target
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
