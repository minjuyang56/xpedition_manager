'''
xpedition-manager / skill_generator

(c) 2025 Siemens Industry Software Inc. & Minju Yang

Turn Xpedition's COM Automation type libraries into an "AI-ready" skill.

This module automates ``win32com.client.makepy`` so that a user who has no idea
what makepy is can run a single call and get:

  1. Python COM bindings for the Xpedition type libraries (real makepy output).
  2. A best-effort API summary (classes / methods / properties / constants).
  3. A ready-to-use skill folder:
       - Claude Code format  -> SKILL.md + references/
       - Cursor / Copilot    -> xpedition-aom.md + references/

Typical usage::

    from xpedition_manager import generate_skill
    generate_skill(output="./skills/xpedition-aom/")

or from the command line::

    python -m xpedition_manager.skill_generator --output ./skills/xpedition-aom/
    xpedition-skill --output ./skills/xpedition-aom/          # console script

Design note
-----------
Binding generation uses ``win32com.client.gencache.EnsureModule`` which builds
from a *registered type library* -- it does **not** need the Xpedition
application to be launched or licensed. ProgID -> CLSID -> TypeLib resolution is
done through the Windows registry so there is no dependency on a particular
pywin32 helper being present.
'''

import os
import re
import shutil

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
    """Turn a ProgID into a filesystem/identifier-safe token."""
    return re.sub(r"[^0-9A-Za-z]+", "_", text).strip("_")


def _parse_version(raw):
    """Parse a registry TypeLib version string like ``"1.0"`` or ``"1.a"``.

    TypeLib version parts are hexadecimal by convention, so try base 16 first
    and fall back to base 10.
    """
    parts = str(raw).split(".")

    def _int(value):
        try:
            return int(value, 16)
        except (TypeError, ValueError):
            try:
                return int(value)
            except (TypeError, ValueError):
                return 0

    major = _int(parts[0]) if parts else 0
    minor = _int(parts[1]) if len(parts) > 1 else 0
    return major, minor


class SkillGenerator:
    """Generate AI-agent skill files from Xpedition COM type libraries."""

    def __init__(self, progids=None, verbose=True):
        """
        Parameters
        ----------
        progids : dict | list | None
            ProgIDs to generate bindings for. ``dict`` maps logical name ->
            ProgID, ``list`` uses the ProgID itself as the name, ``None`` uses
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

    # ------------------------------------------------------------------ #
    # logging
    # ------------------------------------------------------------------ #
    def _log(self, message):
        if self.verbose:
            print(f"[xpedition-skill] {message}")

    # ------------------------------------------------------------------ #
    # registry helpers: ProgID -> CLSID -> TypeLib (guid, major, minor)
    # ------------------------------------------------------------------ #
    def _progid_to_clsid(self, progid):
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{progid}\CLSID") as key:
            return winreg.QueryValueEx(key, "")[0]

    def _highest_typelib_version(self, tlb_guid):
        import winreg

        best = (0, 0)
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"TypeLib\{tlb_guid}") as key:
                index = 0
                while True:
                    try:
                        sub = winreg.EnumKey(key, index)
                    except OSError:
                        break
                    best = max(best, _parse_version(sub))
                    index += 1
        except OSError:
            pass
        return best

    def _clsid_to_typelib(self, clsid):
        """Return ``(typelib_guid, major, minor, lcid)`` for a coclass CLSID."""
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\TypeLib") as key:
            tlb_guid = winreg.QueryValueEx(key, "")[0]

        major = minor = None
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\Version") as key:
                major, minor = _parse_version(winreg.QueryValueEx(key, "")[0])
        except OSError:
            pass

        if major is None:
            major, minor = self._highest_typelib_version(tlb_guid)

        return tlb_guid, major, minor, 0

    # ------------------------------------------------------------------ #
    # binding generation (the makepy automation)
    # ------------------------------------------------------------------ #
    def _generate_binding(self, progid, out_dir):
        """Generate a makepy binding for ``progid`` into ``out_dir``.

        Returns a dict describing the result (paths + resolved typelib info),
        or ``None`` on failure. The Xpedition application does **not** need to
        be running -- only that the type library is registered.
        """
        from win32com.client import gencache

        info = {"progid": progid}
        try:
            clsid = self._progid_to_clsid(progid)
            info["clsid"] = clsid
            tlb_guid, major, minor, lcid = self._clsid_to_typelib(clsid)
            info["typelib"] = tlb_guid
            info["version"] = f"{major}.{minor}"
            self._log(f"{progid}: typelib {tlb_guid} v{major}.{minor}")
            module = gencache.EnsureModule(tlb_guid, lcid, major, minor)
        except OSError as exc:
            # Not in the registry the way we expect -> fall back to launching
            # the object so pywin32 can resolve the typelib from the instance.
            self._log(f"{progid}: registry lookup failed ({exc}); trying EnsureDispatch")
            module = self._fallback_via_dispatch(progid, info)

        if module is None:
            self._log(f"{progid}: could not generate bindings (skipped)")
            return None

        src = getattr(module, "__file__", None)
        if not src or not os.path.exists(src):
            self._log(f"{progid}: generated module has no file on disk (skipped)")
            return None

        dest_name = _safe_name(progid)
        # A demand-built typelib is a package (dir with __init__.py); copy the
        # whole directory. A normal build is a single .py file.
        if os.path.basename(src) == "__init__.py":
            dest = os.path.join(out_dir, dest_name)
            shutil.copytree(os.path.dirname(src), dest, dirs_exist_ok=True)
            info["binding_path"] = os.path.join(dest, "__init__.py")
        else:
            dest = os.path.join(out_dir, dest_name + ".py")
            shutil.copy2(src, dest)
            info["binding_path"] = dest

        info["binding_rel"] = os.path.relpath(info["binding_path"], os.path.dirname(out_dir))
        return info

    def _fallback_via_dispatch(self, progid, info):
        from win32com.client import gencache

        try:
            gencache.EnsureDispatch(progid)  # instantiates + generates
            return gencache.GetModuleForProgID(progid)
        except Exception as exc:  # noqa: BLE001 - COM raises many types
            info["error"] = str(exc)
            return None

    # ------------------------------------------------------------------ #
    # best-effort parsing of makepy output (v1: shallow but useful)
    # ------------------------------------------------------------------ #
    @staticmethod
    def parse_binding(path):
        """Extract classes / methods / properties / constants from a binding.

        This is intentionally shallow and never raises: makepy output is valid
        Python, so even if parsing is imperfect the raw file is still shipped
        for the agent to read directly.
        """
        result = {"classes": {}, "constants": {}}
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                lines = handle.readlines()
        except OSError:
            return result

        class_re = re.compile(r"^class\s+([A-Za-z_]\w*)")
        method_re = re.compile(r"^\s+def\s+([A-Za-z_]\w*)\s*\(")
        const_re = re.compile(r"^\s*([A-Za-z_]\w*)\s*=\s*(-?\d+|0[xX][0-9A-Fa-f]+)\s*$")
        propmap_re = re.compile(r"_prop_map_(get|put)_\s*=")
        propkey_re = re.compile(r'"([A-Za-z_]\w*)"\s*:')

        current = None
        in_propmap = False
        for line in lines:
            cls = class_re.match(line)
            if cls:
                current = cls.group(1)
                result["classes"].setdefault(current, {"methods": [], "properties": []})
                in_propmap = False
                continue

            if current:
                if propmap_re.search(line):
                    in_propmap = True
                    continue
                if in_propmap:
                    for key in propkey_re.findall(line):
                        if key not in result["classes"][current]["properties"]:
                            result["classes"][current]["properties"].append(key)
                    if "}" in line:
                        in_propmap = False
                    continue
                meth = method_re.match(line)
                if meth and not meth.group(1).startswith("_"):
                    name = meth.group(1)
                    if name not in result["classes"][current]["methods"]:
                        result["classes"][current]["methods"].append(name)
                    continue

            const = const_re.match(line)
            if const and not line.startswith((" ", "\t")):
                result["constants"][const.group(1)] = const.group(2)

        return result

    # ------------------------------------------------------------------ #
    # public entry point
    # ------------------------------------------------------------------ #
    def generate(self, output, formats=("claude",), skill_name="xpedition-aom", overwrite=False):
        """Generate the skill.

        Parameters
        ----------
        output : str
            Destination directory for the skill.
        formats : iterable of str
            Any of ``"claude"`` (SKILL.md) and ``"markdown"``/``"cursor"``
            (a plain ``<skill_name>.md``). Both share ``references/``.
        skill_name : str
            Skill identifier used in the SKILL.md frontmatter and filenames.
        overwrite : bool
            Replace an existing non-empty output directory.

        Returns
        -------
        dict
            ``{"output": ..., "bindings": [...], "files": [...]}``.
        """
        formats = [f.lower() for f in formats]
        output = os.path.abspath(output)
        if os.path.isdir(output) and os.listdir(output) and not overwrite:
            raise FileExistsError(
                f"{output} exists and is not empty. Pass overwrite=True to replace it."
            )

        api_dir = os.path.join(output, "references", "api")
        os.makedirs(api_dir, exist_ok=True)

        self._log(f"Generating bindings for {len(self.progids)} ProgID(s)...")
        bindings = []
        for name, progid in self.progids.items():
            info = self._generate_binding(progid, api_dir)
            if info is None:
                continue
            info["name"] = name
            info["summary"] = self.parse_binding(info["binding_path"])
            self._write_binding_summary(info, api_dir)
            bindings.append(info)

        if not bindings:
            raise RuntimeError(
                "No bindings could be generated. Is Xpedition installed and are "
                "its COM type libraries registered on this machine?"
            )

        written = []
        written.append(self._write_progid_table(bindings, output))

        if "claude" in formats:
            written.append(self._write_doc(bindings, output, skill_name, as_skill=True))
        if "markdown" in formats or "cursor" in formats:
            written.append(self._write_doc(bindings, output, skill_name, as_skill=False))

        self._log(f"Done. {len(bindings)} binding(s) -> {output}")
        return {"output": output, "bindings": bindings, "files": written}

    # ------------------------------------------------------------------ #
    # writers
    # ------------------------------------------------------------------ #
    def _write_binding_summary(self, info, api_dir):
        summary = info["summary"]
        lines = [f"# {info['progid']} — API summary", ""]
        lines.append(f"- **ProgID:** `{info['progid']}`")
        if info.get("clsid"):
            lines.append(f"- **CLSID:** `{info['clsid']}`")
        if info.get("typelib"):
            lines.append(f"- **TypeLib:** `{info['typelib']}` (v{info.get('version', '?')})")
        lines.append(f"- **Bindings:** `{os.path.basename(info['binding_path'])}`")
        lines.append("")
        lines.append(
            "> Best-effort extraction. For exact signatures/enums, read the "
            "binding file above."
        )
        lines.append("")

        classes = summary.get("classes", {})
        if classes:
            lines.append(f"## Classes ({len(classes)})")
            lines.append("")
            for cls, members in sorted(classes.items()):
                methods = members.get("methods", [])
                props = members.get("properties", [])
                if not methods and not props:
                    continue
                lines.append(f"### `{cls}`")
                if props:
                    lines.append(f"- **Properties:** {', '.join(f'`{p}`' for p in sorted(props))}")
                if methods:
                    lines.append(f"- **Methods:** {', '.join(f'`{m}()`' for m in sorted(methods))}")
                lines.append("")

        constants = summary.get("constants", {})
        if constants:
            lines.append(f"## Constants ({len(constants)})")
            lines.append("")
            lines.append("| Name | Value |")
            lines.append("| --- | --- |")
            for key in sorted(constants):
                lines.append(f"| `{key}` | `{constants[key]}` |")
            lines.append("")

        path = os.path.join(api_dir, _safe_name(info["progid"]) + ".summary.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines))
        return path

    def _write_progid_table(self, bindings, output):
        lines = ["# Xpedition COM ProgIDs", "", "| Logical name | ProgID | TypeLib | Version | Bindings |", "| --- | --- | --- | --- | --- |"]
        for info in bindings:
            lines.append(
                "| {name} | `{progid}` | `{tlb}` | {ver} | `{bind}` |".format(
                    name=info.get("name", ""),
                    progid=info["progid"],
                    tlb=info.get("typelib", "?"),
                    ver=info.get("version", "?"),
                    bind=os.path.relpath(info["binding_path"], output).replace("\\", "/"),
                )
            )
        lines.append("")
        path = os.path.join(output, "references", "progids.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines))
        return path

    def _write_doc(self, bindings, output, skill_name, as_skill):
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
        else:
            body.append(f"# {skill_name}")
            body.append("")
            body.append(f"> {description}")
        body.append("")
        body.append(
            "This skill was auto-generated from the registered Xpedition COM "
            "type libraries by `xpedition_manager.skill_generator`. The files "
            "under `references/api/` are real `win32com` (makepy) bindings — "
            "read them for exact method signatures and enum values."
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
            "## How to use these references",
            "",
            "1. Read `references/progids.md` for the available COM entry points.",
            "2. For a given object, open its `references/api/<name>.summary.md` "
            "for a quick class/method/property/constant list.",
            "3. When you need exact signatures or the full enum tables, read the "
            "corresponding binding file under `references/api/`.",
            "",
            "### Magic numbers come from enums",
            "",
            "Values like `pcb_doc.CurrentUnit == 2` (mils) are enum constants "
            "defined in the bindings. Prefer looking them up in the generated "
            "constant tables instead of hard-coding integers.",
            "",
            "## Available COM objects",
            "",
        ]
        for info in bindings:
            rel = os.path.relpath(info["binding_path"], output).replace("\\", "/")
            summ = os.path.relpath(
                os.path.join(os.path.dirname(info["binding_path"]), _safe_name(info["progid"]) + ".summary.md"),
                output,
            ).replace("\\", "/")
            n_classes = len(info["summary"].get("classes", {}))
            n_consts = len(info["summary"].get("constants", {}))
            body.append(
                f"- **`{info['progid']}`** — {n_classes} classes, {n_consts} constants "
                f"([summary]({summ}), [bindings]({rel}))"
            )
        body.append("")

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
        description="Generate an AI-agent skill from Xpedition COM type libraries.",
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
    print(f"Generated {len(result['bindings'])} binding(s) in {result['output']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
