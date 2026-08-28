'''
xpedition-manager / skill_generator

(c) 2025 Siemens Industry Software Inc. & Minju Yang

Turn Xpedition's registered COM type libraries into an "AI-ready" skill so
Claude Code (or Cursor / Copilot) can write correct Xpedition automation --
with real method signatures and enum constants instead of guesswork.

How it works
------------
The heavy lifting is in :mod:`xpedition_manager.typelib_introspect`, which
reads the *registered* TypeLib directly (via ``ITypeInfo``) and returns a
language-neutral API model. This module renders that model into a skill:

    skills/xpedition-aom/
        SKILL.md                      # entry point + how to search (small)
        references/
            progids.md                # ProgID -> TypeLib map
            api-index.tsv             # one grep-able line per method/property/enum
            objects/<progid>/<Obj>.md # per-object detail, opened on demand
            objects/<progid>/enums.md # that library's enum constants

The design goal: a customer greps the single ``api-index.tsv`` to locate a
symbol in one pass, then opens only the one object file that matters -- so the
whole 6k-method surface stays cheap for an agent to navigate.

Gating
------
Bindings resolve only where the tool's TypeLib is registered (i.e. Xpedition is
installed). On a machine without it, generation raises ``RuntimeError`` and no
API is emitted -- anyone can ``pip install`` the package, but only an actual
tool owner can produce the API reference.

Typical usage::

    from xpedition_manager import generate_skill
    generate_skill(output="./skills/xpedition-aom/")

or from the command line::

    xpedition-skill --output ./skills/xpedition-aom/
    python -m xpedition_manager.skill_generator --output ./skills/xpedition-aom/
'''

import json
import os
import re
import sys

from .typelib_introspect import introspect_progid, resolve_typelib

__all__ = ["SkillGenerator", "generate_skill", "KNOWN_PROGIDS", "main"]


# ProgIDs this package already talks to (see manager.py). Each maps to a
# human-friendly logical name used for output filenames and documentation.
KNOWN_PROGIDS = {
    "pcb_application": "MGCPCB.ExpeditionPCBApplication",
    "release_environment": "MGCPCBReleaseEnvironmentlib.MGCPCBReleaseEnvServer",
    "automation_licensing": "MGCPCBAutomationLicensing.Application",
    "designer_application": "ViewDraw.Application",
    "constraints_auto": "ConstraintsAuto",
}


def _safe_name(text):
    """Turn an arbitrary name into a filesystem/identifier-safe token."""
    return re.sub(r"[^0-9A-Za-z]+", "_", text).strip("_")


# --------------------------------------------------------------------------- #
# "install once, stay fresh" plumbing
#
# The whole point: a customer runs `xpedition-skill --install` a single time.
# That writes the skill into ~/.claude/skills/ (which Claude Code auto-loads in
# *every* project) and registers a SessionStart hook that re-runs generation
# only when the registered Xpedition version actually changed. Gating is intact
# -- on a machine without the tool nothing is generated and no API leaks.
# --------------------------------------------------------------------------- #
def user_skill_dir(skill_name="xpedition-aom"):
    """The per-user Claude Code skills location: ``~/.claude/skills/<name>/``."""
    return os.path.join(os.path.expanduser("~"), ".claude", "skills", skill_name)


def _settings_path():
    return os.path.join(os.path.expanduser("~"), ".claude", "settings.json")


def _manifest_path(output):
    return os.path.join(output, "references", ".manifest.json")


def _current_versions(progids):
    """``{progid: "major.minor"}`` for every ProgID resolvable on THIS machine.

    Registry-only and cheap -- no TypeLib load, no method walk -- so it is safe
    to call on every Claude session start as a staleness probe.
    """
    versions = {}
    for progid in progids:
        try:
            _clsid, _guid, major, minor = resolve_typelib(progid)
        except OSError:
            continue
        versions[progid] = f"{major}.{minor}"
    return versions


def _read_manifest(output):
    try:
        # utf-8-sig: tolerate a BOM if some editor added one
        with open(_manifest_path(output), encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _write_manifest(output, versions, skill_name):
    path = _manifest_path(output)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"skill_name": skill_name, "progids": versions}, handle, indent=2)


def register_session_hook(skill_name="xpedition-aom", python=None):
    """Register (or refresh) a Claude Code SessionStart hook that keeps the
    installed skill in sync with the machine's Xpedition version.

    Merges into ``~/.claude/settings.json`` without disturbing other hooks, and
    replaces any previous xpedition_manager hook so re-installing is idempotent.

    Returns ``(ok, detail)`` where ``ok`` is False if an unparseable settings
    file was left untouched.
    """
    python = python or sys.executable
    command = f'"{python}" -m xpedition_manager --refresh --if-stale --quiet'

    path = _settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)

    data = {}
    if os.path.exists(path):
        try:
            # utf-8-sig: Claude writes plain UTF-8, but tolerate a stray BOM
            with open(path, encoding="utf-8-sig") as handle:
                data = json.load(handle) or {}
        except ValueError:
            return False, f"{path} is not valid JSON; left untouched (hook not registered)"

    hooks = data.setdefault("hooks", {})
    groups = hooks.get("SessionStart", [])

    # strip any prior xpedition_manager hook, then append the current one
    cleaned = []
    for group in groups:
        kept = [h for h in group.get("hooks", [])
                if "xpedition_manager" not in h.get("command", "")]
        if kept:
            new_group = dict(group)
            new_group["hooks"] = kept
            cleaned.append(new_group)
    cleaned.append({"hooks": [{"type": "command", "command": command}]})
    hooks["SessionStart"] = cleaned

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    return True, path


class SkillGenerator:
    """Generate AI-agent skill files from the registered Xpedition TypeLibs."""

    def __init__(self, progids=None, verbose=True):
        """
        Parameters
        ----------
        progids : dict | list | None
            ProgIDs to introspect. ``dict`` maps logical name -> ProgID, a
            ``list`` uses the ProgID as its own name, ``None`` uses
            :data:`KNOWN_PROGIDS`.
        verbose : bool
            Print progress messages.
        """
        if progids is None:
            self.progids = dict(KNOWN_PROGIDS)
        elif isinstance(progids, dict):
            self.progids = dict(progids)
        else:
            self.progids = {_safe_name(p): p for p in progids}
        self.verbose = verbose

    def _log(self, message):
        if self.verbose:
            print(f"[xpedition-skill] {message}")

    # ------------------------------------------------------------------ #
    # public entry point
    # ------------------------------------------------------------------ #
    def generate(self, output, formats=("claude",), skill_name="xpedition-aom",
                 overwrite=False):
        """Generate the skill from the registered TypeLibs.

        Returns ``{"output": ..., "models": [...], "files": [...]}``.

        Raises
        ------
        FileExistsError
            ``output`` is a non-empty directory and ``overwrite`` is False.
        RuntimeError
            No ProgID could be introspected -- Xpedition (its TypeLibs) is not
            registered on this machine.
        """
        formats = [f.lower() for f in formats]
        output = os.path.abspath(output)
        if os.path.isdir(output) and os.listdir(output) and not overwrite:
            raise FileExistsError(
                f"{output} exists and is not empty. Pass overwrite=True to replace it."
            )

        # Introspect FIRST -- so that on a machine without the tool we raise
        # before creating any directories and never leave a phantom skill dir
        # behind (which Claude would otherwise pick up as an empty skill).
        self._log(f"Introspecting {len(self.progids)} ProgID(s) from the registry...")
        models = []
        for logical, progid in self.progids.items():
            try:
                model = introspect_progid(progid, logical=logical)
            except OSError as exc:
                self._log(f"{progid}: not registered on this machine ({exc}); skipped")
                continue
            models.append(model)
            self._log(
                f"{progid}: {len(model.objects)} objects, {model.method_count()} methods, "
                f"{model.property_count()} properties, {len(model.enums)} enums"
            )

        if not models:
            raise RuntimeError(
                "No TypeLibs could be introspected. Is Xpedition installed and are "
                "its COM type libraries registered on this machine? The API "
                "reference can only be generated by an installed tool owner."
            )

        obj_root = os.path.join(output, "references", "objects")
        os.makedirs(obj_root, exist_ok=True)

        files = []
        files.extend(self._write_object_files(models, obj_root))
        files.append(self._write_api_index(models, output))
        files.append(self._write_progid_table(models, output))
        for fmt in ("claude", "markdown", "cursor"):
            if fmt in formats:
                files.append(self._write_doc(models, output, skill_name,
                                             as_skill=(fmt == "claude")))

        self._log(f"Done. {len(models)} library(ies) -> {output}")
        return {"output": output, "models": models, "files": files}

    # ------------------------------------------------------------------ #
    # writers
    # ------------------------------------------------------------------ #
    def _obj_relpath(self, model, obj_name):
        return f"references/objects/{model.logical}/{_safe_name(obj_name)}.md"

    def _enums_relpath(self, model):
        return f"references/objects/{model.logical}/enums.md"

    def _write_object_files(self, models, obj_root):
        written = []
        for model in models:
            mdir = os.path.join(obj_root, model.logical)
            os.makedirs(mdir, exist_ok=True)

            for name, obj in sorted(model.objects.items()):
                lines = [f"# `{name}`  ({obj.kind})", ""]
                lines.append(f"From **{model.progid}** (TypeLib `{model.libname}` "
                             f"v{model.version}).")
                if obj.doc:
                    lines.append("")
                    lines.append(f"> {obj.doc}")
                lines.append("")

                if obj.properties:
                    lines.append(f"## Properties ({len(obj.properties)})")
                    lines.append("")
                    lines.append("| Property | Type | Access |")
                    lines.append("| --- | --- | --- |")
                    for pname in sorted(obj.properties):
                        prop = obj.properties[pname]
                        lines.append(f"| `{prop.name}` | `{prop.type}` | {prop.access()} |")
                    lines.append("")

                if obj.methods:
                    lines.append(f"## Methods ({len(obj.methods)})")
                    lines.append("")
                    for mname in sorted(obj.methods):
                        method = obj.methods[mname]
                        lines.append(f"- `{method.signature()}`")
                        if method.doc:
                            lines.append(f"  - {method.doc}")
                    lines.append("")

                path = os.path.join(mdir, _safe_name(name) + ".md")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(lines))
                written.append(path)

            # one enums file per library
            if model.enums:
                lines = [f"# Enums — {model.progid}", ""]
                for ename in sorted(model.enums):
                    enum = model.enums[ename]
                    lines.append(f"## `{enum.name}`")
                    lines.append("")
                    lines.append("| Member | Value |")
                    lines.append("| --- | --- |")
                    for member, value in enum.members:
                        lines.append(f"| `{member}` | `{value}` |")
                    lines.append("")
                path = os.path.join(mdir, "enums.md")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(lines))
                written.append(path)

        return written

    def _write_api_index(self, models, output):
        """One grep-able line per symbol: ``symbol<TAB>kind<TAB>sig<TAB>ref``."""
        rows = ["symbol\tkind\tsignature\tref"]
        for model in models:
            for name, obj in sorted(model.objects.items()):
                ref = self._obj_relpath(model, name)
                for mname in sorted(obj.methods):
                    method = obj.methods[mname]
                    rows.append(f"{name}.{mname}\tmethod\t{method.signature()}\t{ref}")
                for pname in sorted(obj.properties):
                    prop = obj.properties[pname]
                    rows.append(f"{name}.{pname}\tproperty({prop.access()})\t"
                                f"{prop.signature()}\t{ref}")
            eref = self._enums_relpath(model)
            for ename in sorted(model.enums):
                enum = model.enums[ename]
                for member, value in enum.members:
                    rows.append(f"{enum.name}.{member}\tenum\t"
                                f"{enum.name}.{member} = {value}\t{eref}")

        path = os.path.join(output, "references", "api-index.tsv")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(rows) + "\n")
        self._log(f"Wrote api-index.tsv ({len(rows) - 1} symbols)")
        return path

    def _write_progid_table(self, models, output):
        lines = ["# Xpedition COM ProgIDs", "",
                 "| Logical name | ProgID | TypeLib | Version | Objects | Methods | Enums |",
                 "| --- | --- | --- | --- | --- | --- | --- |"]
        for model in models:
            lines.append(
                f"| {model.logical} | `{model.progid}` | `{model.libname}` | "
                f"{model.version} | {len(model.objects)} | {model.method_count()} | "
                f"{len(model.enums)} |"
            )
        lines.append("")
        path = os.path.join(output, "references", "progids.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines))
        return path

    def _write_doc(self, models, output, skill_name, as_skill):
        description = (
            "Drive Siemens Xpedition (PCB layout & Designer) through its COM "
            "Automation API from Python using the xpedition-manager package. "
            "Use when automating Xpedition: querying nets/components, units, "
            "constraints, or scripting against ExpeditionPCBApplication / "
            "ViewDraw.Application."
        )

        body = []
        if as_skill:
            body += ["---", f"name: {skill_name}", f"description: {description}", "---", ""]
        body.append(f"# {skill_name}")
        body.append("")
        body.append(
            "This skill was auto-generated from the **registered** Xpedition COM "
            "type libraries by `xpedition_manager.skill_generator` -- so the "
            "method signatures and enum values below are exact for the version "
            "installed on this machine."
        )
        body += ["", "## Setup", "", "```bash", "pip install xpedition-manager", "```", ""]
        body += [
            "```python",
            "from xpedition_manager import XpeditionManager",
            "",
            "manager = XpeditionManager()",
            "manager.initialize_pcb()      # PCB layout   (manager.pcb_app / manager.pcb_doc)",
            "# manager.initialize_design() # Designer     (manager.design_app)",
            "```",
            "",
        ]
        body += [
            "## How to find a method (do this before writing automation)",
            "",
            "The full API is large, so it is indexed for search instead of dumped "
            "inline:",
            "",
            "1. **Search** `references/api-index.tsv` for the object, method, "
            "property, or enum you need — it has one line per symbol:",
            "   ```",
            "   symbol\\tkind\\tsignature\\tref",
            "   ```",
            "   e.g. grep for `GetNets` or `CurrentUnit` to get the exact "
            "signature and the file that documents it.",
            "2. **Open** the `ref` file (under `references/objects/<progid>/`) for "
            "the object's full method/property list.",
            "3. **Enum values** live in each library's `enums.md`; prefer looking "
            "up a constant (e.g. units) over hard-coding an integer.",
            "",
            "### Entry points",
            "",
        ]
        for model in models:
            n_obj = len(model.objects)
            n_meth = model.method_count()
            n_enum = len(model.enums)
            body.append(
                f"- **`{model.progid}`** — {n_obj} objects, {n_meth} methods, "
                f"{n_enum} enums "
                f"([objects](references/objects/{model.logical}/), "
                f"[enums]({self._enums_relpath(model)}))"
            )
        body += [
            "",
            "See `references/progids.md` for the ProgID → TypeLib map and "
            "`references/api-index.tsv` for the searchable index.",
            "",
        ]

        filename = "SKILL.md" if as_skill else f"{skill_name}.md"
        path = os.path.join(output, filename)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(body))
        self._log(f"Wrote {filename}")
        return path


def generate_skill(output="./skills/xpedition-aom/", progids=None, formats=("claude",),
                   skill_name="xpedition-aom", overwrite=False, verbose=True):
    """Convenience wrapper around :class:`SkillGenerator`.

    Example
    -------
    >>> from xpedition_manager import generate_skill
    >>> generate_skill(output="./skills/xpedition-aom/")
    """
    generator = SkillGenerator(progids=progids, verbose=verbose)
    return generator.generate(
        output=output, formats=formats, skill_name=skill_name, overwrite=overwrite
    )


_DEFAULT_OUTPUT = "./skills/xpedition-aom/"


def main(argv=None):
    """Console entry point: ``xpedition-skill`` / ``python -m ...skill_generator``."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="xpedition-skill",
        description="Generate an AI-agent skill from the registered Xpedition "
                    "COM type libraries.",
    )
    parser.add_argument("-o", "--output", default=_DEFAULT_OUTPUT,
                        help="Output directory (default: ./skills/xpedition-aom/)")
    parser.add_argument("--install", action="store_true",
                        help="Generate into ~/.claude/skills/ and register an "
                             "auto-refresh hook so Claude Code sees the API in "
                             "every project. Run this once after pip install.")
    parser.add_argument("--refresh", action="store_true",
                        help="Regenerate the installed skill in ~/.claude/skills/ "
                             "(this is what the auto-refresh hook runs).")
    parser.add_argument("--if-stale", dest="if_stale", action="store_true",
                        help="With --refresh: only regenerate when the registered "
                             "Xpedition version actually changed. Cheap no-op "
                             "otherwise, so it is safe to run on every session.")
    parser.add_argument("-f", "--format", dest="formats", action="append",
                        choices=["claude", "markdown", "cursor"],
                        help="Output format(s); repeatable. Default: claude")
    parser.add_argument("--name", default="xpedition-aom", help="Skill name")
    parser.add_argument("--progid", dest="progids", action="append",
                        help="Extra/override ProgID to include; repeatable")
    parser.add_argument("--overwrite", action="store_true",
                        help="Replace a non-empty output directory")
    parser.add_argument("-q", "--quiet", action="store_true", help="Suppress progress output")
    args = parser.parse_args(argv)

    installing = args.install or args.refresh
    # --install / --refresh target the per-user Claude skills dir unless the
    # caller explicitly overrode --output.
    if installing and args.output == _DEFAULT_OUTPUT:
        output = user_skill_dir(args.name)
    else:
        output = os.path.abspath(args.output)
    overwrite = args.overwrite or installing

    check_progids = list(args.progids) if args.progids else list(KNOWN_PROGIDS.values())

    # Staleness gate: the hook runs `--refresh --if-stale` on every session, so
    # keep it a fast registry-only probe and bail out when nothing changed.
    if args.refresh and args.if_stale:
        current = _current_versions(check_progids)
        if not current:
            # tool not installed here -- never break a Claude session over it
            return 0
        manifest = _read_manifest(output)
        if manifest is not None and manifest.get("progids") == current:
            if not args.quiet:
                print("[xpedition-skill] up to date; nothing to regenerate")
            return 0

    try:
        result = generate_skill(
            output=output,
            progids=args.progids,
            formats=tuple(args.formats or ["claude"]),
            skill_name=args.name,
            overwrite=overwrite,
            verbose=not args.quiet,
        )
    except (RuntimeError, OSError) as exc:
        message = (f"No Xpedition type libraries are registered on this machine, "
                   f"so no API reference was generated ({exc}).")
        if args.refresh:
            # invoked by the hook -- stay silent-ish and never fail the session
            if not args.quiet:
                print(f"[xpedition-skill] {message}")
            return 0
        print(f"[xpedition-skill] {message}")
        return 1

    # record the versions we generated from, for the next staleness check
    versions = {model.progid: model.version for model in result["models"]}
    _write_manifest(output, versions, args.name)

    if args.install:
        ok, detail = register_session_hook(args.name)
        print(f"\n[xpedition-skill] Installed skill for {len(result['models'])} "
              f"library(ies) -> {output}")
        print("[xpedition-skill] Claude Code will now auto-load it in every project.")
        if ok:
            print(f"[xpedition-skill] Auto-refresh hook registered in {detail}")
        else:
            print(f"[xpedition-skill] Note: {detail}")
    else:
        print(f"Generated {len(result['models'])} library(ies) in {result['output']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
