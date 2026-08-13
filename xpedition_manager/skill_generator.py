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

import os
import re

from .typelib_introspect import introspect_progid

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

        obj_root = os.path.join(output, "references", "objects")
        os.makedirs(obj_root, exist_ok=True)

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


def main(argv=None):
    """Console entry point: ``xpedition-skill`` / ``python -m ...skill_generator``."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="xpedition-skill",
        description="Generate an AI-agent skill from the registered Xpedition "
                    "COM type libraries.",
    )
    parser.add_argument("-o", "--output", default="./skills/xpedition-aom/",
                        help="Output directory (default: ./skills/xpedition-aom/)")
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

    result = generate_skill(
        output=args.output,
        progids=args.progids,
        formats=tuple(args.formats or ["claude"]),
        skill_name=args.name,
        overwrite=args.overwrite,
        verbose=not args.quiet,
    )
    print(f"Generated {len(result['models'])} library(ies) in {result['output']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
