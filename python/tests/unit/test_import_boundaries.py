"""架构模块依赖边界 AST 静态测试（设计文档 5.2 节，阶段一 1.3）。

强制约束 ``python/n2s`` 各顶层模块之间的单向依赖有向无环图（DAG）与网络隔离：
- ``n2s.core`` 不依赖任何其他 ``n2s`` 子包，且不导入任何网络库；
- ``n2s.ingest`` 仅依赖 ``n2s.core`` 与自身，不依赖 ``llm``/``stages`` 或网络库；
- ``n2s.llm`` 仅依赖 ``n2s.core``、``n2s.env`` 与自身；
- ``n2s.resolvers`` 仅依赖 ``n2s.core`` 与自身；
- ``n2s.stages`` 不得反向依赖 ``pipeline``、``review``、``player``、``cli``；
- ``n2s.pipeline`` 不得反向依赖 ``review``、``player``、``eval``、``cli``；
- ``n2s.review``、``n2s.eval``、``n2s.player`` 均不得反向依赖 ``n2s.cli``。
"""

import ast
from pathlib import Path

N2S_ROOT = Path(__file__).resolve().parents[2] / "n2s"

FORBIDDEN_NETWORK_LIBS: set[str] = {
    "httpx",
    "requests",
    "aiohttp",
    "urllib",
    "socket",
    "websocket",
}

ALLOWED_INTERNAL_TOP_MODULES: dict[str, set[str]] = {
    "core": {"core"},
    "env": {"env"},
    "config": {"config", "core", "llm"},
    "ingest": {"ingest", "core"},
    "llm": {"llm", "core", "env"},
    "resolvers": {"resolvers", "core"},
    "stages": {"stages", "core", "ingest", "llm", "resolvers", "eval"},
    "pipeline": {"pipeline", "stages", "ingest", "resolvers", "llm", "core", "config", "env"},
    "eval": {"eval", "core", "pipeline", "ingest"},
    "player": {"player", "core"},
    "review": {"review", "pipeline", "player", "llm", "core"},
    "studio": {
        "studio",
        "review",
        "pipeline",
        "player",
        "ingest",
        "llm",
        "config",
        "env",
        "core",
    },
    "cli": {
        "cli",
        "studio",
        "pipeline",
        "review",
        "eval",
        "player",
        "stages",
        "ingest",
        "resolvers",
        "llm",
        "core",
        "config",
        "env",
    },
}


def _extract_imports(py_file: Path) -> tuple[set[str], set[str]]:
    """解析 Python 文件的 AST，返回 (n2s 内部子模块集合, 外部顶层包名集合)。"""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    n2s_modules: set[str] = set()
    external_roots: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name == "n2s" or name.startswith("n2s."):
                    parts = name.split(".")
                    if len(parts) >= 2:
                        n2s_modules.add(parts[1])
                else:
                    external_roots.add(name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            # EPUB 书内路径的离线解析，继续禁止 urllib.request 和包级导入。
            if mod == "urllib.parse" and all(a.name in {"urlsplit", "unquote"} for a in node.names):
                continue
            if mod == "n2s":
                for alias in node.names:
                    n2s_modules.add(alias.name.split(".")[0])
            elif mod.startswith("n2s."):
                parts = mod.split(".")
                if len(parts) >= 2:
                    n2s_modules.add(parts[1])
            elif mod and node.level == 0:
                external_roots.add(mod.split(".")[0])

    return n2s_modules, external_roots


def _top_module_name(py_file: Path) -> str | None:
    rel = py_file.relative_to(N2S_ROOT)
    parts = rel.parts
    if len(parts) == 1:
        stem = py_file.stem
        return None if stem == "__init__" else stem
    return parts[0]


def test_internal_module_dependency_dag() -> None:
    violations: list[str] = []
    for py_file in sorted(N2S_ROOT.rglob("*.py")):
        top_mod = _top_module_name(py_file)
        if top_mod is None:
            continue
        allowed = ALLOWED_INTERNAL_TOP_MODULES.get(top_mod)
        assert allowed is not None, f"Unclassified top-level module: {top_mod} ({py_file})"
        n2s_imps, _ = _extract_imports(py_file)
        forbidden = sorted(n2s_imps - allowed)
        if forbidden:
            rel_path = py_file.relative_to(N2S_ROOT).as_posix()
            violations.append(
                f"{rel_path} (in n2s.{top_mod}) imports forbidden internal modules: {forbidden}"
            )
    assert not violations, "Architecture DAG boundary violations:\n" + "\n".join(violations)


def test_offline_path_parsing_does_not_exempt_url_requests(tmp_path):
    source = tmp_path / "links.py"
    source.write_text("from urllib.parse import urlsplit, unquote\n", encoding="utf-8")
    assert _extract_imports(source)[1] == set()
    source.write_text("from urllib.request import urlopen\n", encoding="utf-8")
    assert _extract_imports(source)[1] == {"urllib"}


def test_core_and_ingest_never_import_network_libraries() -> None:
    violations: list[str] = []
    for subpkg in ("core", "ingest", "stages/det"):
        target_dir = N2S_ROOT / subpkg
        for py_file in sorted(target_dir.rglob("*.py")):
            _, ext_roots = _extract_imports(py_file)
            bad_net = sorted(ext_roots & FORBIDDEN_NETWORK_LIBS)
            if bad_net:
                rel_path = py_file.relative_to(N2S_ROOT).as_posix()
                violations.append(f"{rel_path} imports forbidden network libraries: {bad_net}")
    assert not violations, "Deterministic/Core network isolation violations:\n" + "\n".join(
        violations
    )


def test_executors_have_no_literal_han_patterns_or_keyword_tables():
    staging = N2S_ROOT / "stages" / "det"
    violations = []
    for path in sorted(staging.rglob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        patterns = [
            stmt.value
            for stmt in tree.body
            if isinstance(stmt, (ast.Assign, ast.AnnAssign))
            and isinstance(stmt.value, (ast.List, ast.Set, ast.Tuple, ast.Dict))
        ]
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                patterns.append(node)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
                if (
                    node.func.attr in {"startswith", "endswith"}
                    or ast.unparse(node.func.value) == "re"
                ):
                    patterns.append(node.args[0])
        for expr in patterns:
            for part in ast.walk(expr):
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    if any("\u3400" <= ch <= "\u9fff" for ch in part.value):
                        violations.append(f"{path.name}:{part.lineno} {part.value!r}")
    assert not violations, "\n".join(violations)


def test_s5_staging_is_purely_deterministic() -> None:
    staging = N2S_ROOT / "stages" / "det"
    for name in ("s5_staging.py", "stage_tracker.py", "stage_layout.py"):
        n2s_imps, ext_roots = _extract_imports(staging / name)
        assert n2s_imps <= {"core", "stages"}, f"{name} imported unexpected modules: {n2s_imps}"
        assert not (ext_roots & FORBIDDEN_NETWORK_LIBS)
