'''
xpedition-manager / typelib_introspect

(c) 2025 Siemens Industry Software Inc. & Minju Yang

Read the *registered* Xpedition COM type libraries directly and build a
language-neutral API model: every object, method (with parameter names and
types), property, and enum constant -- pulled from the TypeLib via
``ITypeInfo``, not by regex-scraping generated Python.

Why this exists
---------------
The type library only resolves on a machine where the Xpedition tool is
actually installed (its TypeLib is registered in the Windows registry). So the
full API surface can only be produced by a real tool owner -- exactly the
gating we want for an open-source package: anyone can ``pip install`` it, but
only a licensed/installed customer can generate the method reference their
AI agent reads.

Nothing here needs the application to be *running* or a license checked out --
only that the TypeLib is registered.
'''

import winreg

import pythoncom

__all__ = ["ApiModel", "ApiObject", "Method", "Property", "Enum",
           "introspect_progid", "resolve_typelib"]


# COM plumbing (IUnknown / IDispatch) -- never part of the user-facing API.
_PLUMBING = {
    "QueryInterface", "AddRef", "Release",
    "GetTypeInfoCount", "GetTypeInfo", "GetIDsOfNames", "Invoke",
}

# VARIANT type code -> a readable, Python-oriented type name. Xpedition
# customers drive this from Python (win32com), so map to Python-ish names.
_VT = {
    pythoncom.VT_BOOL: "bool",
    pythoncom.VT_BSTR: "str", pythoncom.VT_LPSTR: "str", pythoncom.VT_LPWSTR: "str",
    pythoncom.VT_I1: "int", pythoncom.VT_I2: "int", pythoncom.VT_I4: "int",
    pythoncom.VT_I8: "int", pythoncom.VT_INT: "int",
    pythoncom.VT_UI1: "int", pythoncom.VT_UI2: "int", pythoncom.VT_UI4: "int",
    pythoncom.VT_UI8: "int", pythoncom.VT_UINT: "int",
    pythoncom.VT_R4: "float", pythoncom.VT_R8: "float",
    pythoncom.VT_CY: "Decimal", pythoncom.VT_DECIMAL: "Decimal",
    pythoncom.VT_DATE: "datetime",
    pythoncom.VT_VARIANT: "Any",
    pythoncom.VT_DISPATCH: "object", pythoncom.VT_UNKNOWN: "object",
    pythoncom.VT_VOID: "None", pythoncom.VT_HRESULT: "None",
    pythoncom.VT_EMPTY: "None", pythoncom.VT_NULL: "None",
    pythoncom.VT_ERROR: "int",
}

_INVOKE = {
    pythoncom.INVOKE_FUNC: "method",
    pythoncom.INVOKE_PROPERTYGET: "get",
    pythoncom.INVOKE_PROPERTYPUT: "put",
    pythoncom.INVOKE_PROPERTYPUTREF: "put",
}


# --------------------------------------------------------------------------- #
# model
# --------------------------------------------------------------------------- #
class Method:
    __slots__ = ("name", "params", "returns", "doc")

    def __init__(self, name, params, returns, doc=""):
        self.name = name
        self.params = params          # list of (pname, ptype, optional)
        self.returns = returns
        self.doc = doc

    def signature(self):
        parts = []
        for pname, ptype, optional in self.params:
            token = f"{pname}: {ptype}"
            if optional:
                token += " = ..."
            parts.append(token)
        return f"{self.name}({', '.join(parts)}) -> {self.returns}"


class Property:
    __slots__ = ("name", "type", "readable", "writable")

    def __init__(self, name, type_, readable=False, writable=False):
        self.name = name
        self.type = type_
        self.readable = readable
        self.writable = writable

    def access(self):
        rw = ("r" if self.readable else "") + ("w" if self.writable else "")
        return rw or "?"

    def signature(self):
        return f"{self.name}: {self.type}"


class Enum:
    __slots__ = ("name", "members")

    def __init__(self, name):
        self.name = name
        self.members = []             # list of (member_name, value)


class ApiObject:
    __slots__ = ("name", "kind", "doc", "methods", "properties")

    def __init__(self, name, kind, doc=""):
        self.name = name
        self.kind = kind              # "dispatch" | "interface"
        self.doc = doc
        self.methods = {}             # name -> Method
        self.properties = {}          # name -> Property

    def is_empty(self):
        return not self.methods and not self.properties


class ApiModel:
    __slots__ = ("progid", "logical", "libname", "typelib", "version",
                 "objects", "enums", "coclasses")

    def __init__(self, progid, logical, libname, typelib, version):
        self.progid = progid
        self.logical = logical        # filesystem-friendly logical name
        self.libname = libname
        self.typelib = typelib
        self.version = version
        self.objects = {}             # name -> ApiObject
        self.enums = {}               # name -> Enum
        self.coclasses = {}           # coclass name -> default interface name

    def method_count(self):
        return sum(len(o.methods) for o in self.objects.values())

    def property_count(self):
        return sum(len(o.properties) for o in self.objects.values())


# --------------------------------------------------------------------------- #
# registry: ProgID -> TypeLib (guid, major, minor)
# --------------------------------------------------------------------------- #
def _parse_version(raw):
    """TypeLib version parts are hex by convention; fall back to decimal."""
    out = []
    for part in str(raw).split("."):
        try:
            out.append(int(part, 16))
        except (TypeError, ValueError):
            try:
                out.append(int(part))
            except (TypeError, ValueError):
                out.append(0)
    while len(out) < 2:
        out.append(0)
    return out[0], out[1]


def resolve_typelib(progid):
    """ProgID -> ``(clsid, typelib_guid, major, minor)`` via the registry.

    Raises ``OSError`` if the ProgID / CLSID / TypeLib is not registered --
    i.e. the tool is not installed on this machine.
    """
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{progid}\CLSID") as key:
        clsid = winreg.QueryValueEx(key, "")[0]
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\TypeLib") as key:
        tlb_guid = winreg.QueryValueEx(key, "")[0]

    pinned = None
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\Version") as key:
            pinned = winreg.QueryValueEx(key, "")[0]
    except OSError:
        pass

    # enumerate the registered versions and pick the pinned one, else highest
    versions = []
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"TypeLib\{tlb_guid}") as key:
        index = 0
        while True:
            try:
                versions.append(winreg.EnumKey(key, index))
                index += 1
            except OSError:
                break
    if not versions:
        raise OSError(f"TypeLib {tlb_guid} has no registered versions")

    chosen = pinned if pinned in versions else max(versions, key=_parse_version)
    major, minor = _parse_version(chosen)
    return clsid, tlb_guid, major, minor


# --------------------------------------------------------------------------- #
# type-name resolution
# --------------------------------------------------------------------------- #
def _typename(tdesc, tinfo):
    """Render a TYPEDESC as a readable type name.

    A TYPEDESC is either a bare VT integer (a simple type) or a
    ``(vt, sub)`` tuple. Pointers and arrays recurse; user-defined types are
    resolved to the referenced type's name via ``GetRefTypeInfo``.
    """
    if isinstance(tdesc, int):
        return _VT.get(tdesc, "object")
    vt = tdesc[0]
    if vt == pythoncom.VT_PTR:
        return _typename(tdesc[1], tinfo)
    if vt in (pythoncom.VT_SAFEARRAY, pythoncom.VT_CARRAY):
        return _typename(tdesc[1], tinfo) + "[]"
    if vt == pythoncom.VT_USERDEFINED:
        try:
            ref = tinfo.GetRefTypeInfo(tdesc[1])
            return ref.GetDocumentation(-1)[0] or "object"
        except pythoncom.com_error:
            return "object"
    return _VT.get(vt, "object")


def _is_optional(elemdesc):
    """ELEMDESC is ``(typedesc, paramdesc)``; paramdesc carries PARAMFLAGs."""
    try:
        flags = elemdesc[1][0]
        return bool(flags & pythoncom.PARAMFLAG_FOPT)
    except (IndexError, TypeError):
        return False


# --------------------------------------------------------------------------- #
# walk one type library
# --------------------------------------------------------------------------- #
def _walk_object(tinfo, ta, obj):
    """Populate ``obj`` (an ApiObject) with methods/properties from ``tinfo``."""
    for i in range(ta.cFuncs):
        fd = tinfo.GetFuncDesc(i)
        names = tinfo.GetNames(fd.memid)
        if not names:
            continue
        fname = names[0]
        if fname in _PLUMBING or fname.startswith("_"):
            continue

        kind = _INVOKE.get(fd.invkind, "method")
        # fd.rettype is an ELEMDESC (tdesc, paramdesc, ...) -- unwrap to the
        # TYPEDESC before resolving, exactly like the argument elemdescs.
        rettype = _typename(fd.rettype[0], tinfo)

        if kind in ("get", "put"):
            prop = obj.properties.get(fname) or Property(fname, rettype)
            if kind == "get":
                prop.readable = True
                prop.type = rettype
            else:
                prop.writable = True
                # 'put' return is void; the value type is the first argument
                if fd.args:
                    prop.type = _typename(fd.args[0][0], tinfo)
            obj.properties[fname] = prop
            continue

        params = []
        for elem, pname in zip(fd.args, names[1:]):
            params.append((pname, _typename(elem[0], tinfo), _is_optional(elem)))
        obj.methods[fname] = Method(fname, params, rettype,
                                    tinfo.GetDocumentation(fd.memid)[1] or "")


def introspect_progid(progid, logical=None):
    """Introspect one ProgID's TypeLib into an :class:`ApiModel`.

    Parameters
    ----------
    progid : str
        e.g. ``"MGCPCB.ExpeditionPCBApplication"``.
    logical : str | None
        Filesystem-friendly name used to namespace output files. Defaults to
        the ProgID with non-alphanumerics collapsed to ``_``.

    Raises
    ------
    OSError
        The ProgID/TypeLib is not registered (tool not installed here).
    """
    import re

    if logical is None:
        logical = re.sub(r"[^0-9A-Za-z]+", "_", progid).strip("_")

    clsid, tlb_guid, major, minor = resolve_typelib(progid)
    lib = pythoncom.LoadRegTypeLib(tlb_guid, major, minor, 0)
    libname = lib.GetDocumentation(-1)[0]
    model = ApiModel(progid, logical, libname, tlb_guid, f"{major}.{minor}")

    for i in range(lib.GetTypeInfoCount()):
        tinfo = lib.GetTypeInfo(i)
        ta = tinfo.GetTypeAttr()
        name = tinfo.GetDocumentation(-1)[0]
        kind = ta.typekind

        if kind == pythoncom.TKIND_ENUM:
            enum = Enum(name)
            for v in range(ta.cVars):
                vd = tinfo.GetVarDesc(v)
                vnames = tinfo.GetNames(vd.memid)
                if vnames:
                    enum.members.append((vnames[0], vd.value))
            if enum.members:
                # some libraries expose several unnamed/duplicate enum blocks
                model.enums.setdefault(name or f"Enum{i}", enum)
            continue

        if kind == pythoncom.TKIND_COCLASS:
            # record the friendly coclass -> default interface mapping
            for j in range(ta.cImplTypes):
                try:
                    flags = tinfo.GetImplTypeFlags(j)
                    if flags & pythoncom.IMPLTYPEFLAG_FDEFAULT or ta.cImplTypes == 1:
                        href = tinfo.GetRefTypeOfImplType(j)
                        iface = tinfo.GetRefTypeInfo(href)
                        model.coclasses[name] = iface.GetDocumentation(-1)[0]
                        break
                except pythoncom.com_error:
                    continue
            continue

        if kind in (pythoncom.TKIND_DISPATCH, pythoncom.TKIND_INTERFACE):
            obj = model.objects.get(name)
            if obj is None:
                obj = ApiObject(
                    name,
                    "dispatch" if kind == pythoncom.TKIND_DISPATCH else "interface",
                    tinfo.GetDocumentation(-1)[1] or "",
                )
                model.objects[name] = obj
            _walk_object(tinfo, ta, obj)

    # drop objects that ended up with nothing user-facing
    model.objects = {n: o for n, o in model.objects.items() if not o.is_empty()}
    return model
