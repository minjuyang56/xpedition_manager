# Xpedition Manager

`xpedition_manager` is a Python package that sets up the Xpedition Designer and PCB layout environment more easily and quickly. This package helps automate your Xpedition environment and integrates with related applications. 

You can check **xpedition_manager/manager.py** here.

## Prerequisites

Before using `xpedition_manager`, ensure you have the following installed and configured:

- **Xpedition Application**: Xpedition PCB and/or Designer application must be installed on your machine.
- **License**: A valid license for Xpedition is required to run this package.

## Installing Guide

install xpedition-manager using pip
```bash
pip install xpedition-manager==0.2
```
## Examples
### 1. Import and reference the XpeditionManager
To use the `XpeditionManager`, simply import it and initialize the environment as needed.
```python
from xpedition_manager import XpeditionManager

# Create an instance of the XpeditionManager
manager = XpeditionManager()

# If you want to set up the Xpedition Designer environment:
manager.initialize_design()

# If you want to set up the Xpedition PCB layout environment:
manager.initialize_pcb()

# If you want to set up both the Xpedition both Designer and PCB layout environments:
manager.initialize_design_and_pcb()
```

### 2. Inherit xpedition-manager (for PCB)
The following example demonstrates how to extend the XpeditionManager class to add custom functionality:
```python
from xpedition_manager import XpeditionManager

class ExtendedXpeditionManager(XpeditionManager):
    def __init__(self):
        XpeditionManager.__init__(self) 
        self.initialize_pcb() # When this line is executed, self.pcb_app and self.pcb_doc are determined.

    def get_selected_nets(self):
        selected_nets_com = self.pcb_doc.GetNets(1)
        return selected_nets_com

    def get_current_unit(self):
        current_unit = self.pcb_doc.CurrentUnit
        if current_unit == 2:
            return "mils"
        elif current_unit == 3:
            return "inch"
        elif current_unit == 4:
            return "mm"
        elif current_unit == 5:
            return "um"

def main():
    extended_xpedition_manager = ExtendedXpeditionManager()

    # Display selected nets
    for net in extended_xpedition_manager.get_selected_nets():
        print('selected net:', net.Name)

    # Display the current unit
    print('unit:', extended_xpedition_manager.get_current_unit())

if __name__ == "__main__":
    main()

```

### 3. Example for Designer
The following example demonstrates how to use XpeditionManager to list components with a reference designator starting with "R" in the Xpedition Designer environment:
```python
from xpedition_manager import XpeditionManager

manager = XpeditionManager()
manager.initialize_design()

vdapp = manager.design_app
SchematicSheetDocs = vdapp.SchematicSheetDocuments() 
vdview = vdapp.ActiveView 

def findComponentFromCurrentView(alpha):
    components = vdview.Query(128, 0)
    
    for comp in components:
        compResDef = comp.RefDes
        compName = comp.GetName(1)
        print(compName, compResDef)

def main():
    findComponentFromCurrentView('R')
    
if __name__=="__main__":
    main()
```

## Use with Claude Code / AI agents

![How the AI guide is built](docs/images/ai-guide-overview.png)

`xpedition_manager` can turn Xpedition's COM Automation API into an **AI-agent skill** so that Claude Code, Cursor, or Copilot can write correct Xpedition automation for you — with real method signatures and enum constants instead of guesswork.

Under the hood it reads the **registered** Xpedition type libraries directly (via `ITypeInfo`) and renders every object, method, property, and enum into a searchable skill. No hand-written docs, no regex — the signatures are exact for the version installed on your machine.

**Only a tool owner can generate it.** The type library resolves only where Xpedition is actually installed (registered in the Windows registry). Anyone can `pip install` this open-source package, but the API reference can only be produced on a machine with the tool — so `pip install` alone never exposes the API.

### Quick start — one line, then Claude just knows the API

```bash
pip install xpedition-manager
xpedition-skill --install
```

`--install` does everything a customer needs:

1. Reads this machine's **registered** Xpedition type libraries (nothing happens on a machine without the tool — gating is automatic).
2. Writes the skill into `~/.claude/skills/xpedition-aom/`, which **Claude Code auto-loads in every project** — so from any folder, Claude already knows the exact methods, properties, and enums.
3. Registers a `SessionStart` hook so the reference **stays in sync** with the installed Xpedition version: on every session it does a cheap registry version-check and only regenerates when you've upgraded Xpedition (otherwise it is an instant no-op).

That is the whole setup. Open Claude Code in any project and ask it to automate Xpedition — it writes correct code against your installed version with no further steps.

> The hook command is `python -m xpedition_manager --refresh --if-stale --quiet`; it is version-guarded, and on a machine where Xpedition is absent it exits quietly without touching your session.

### Generate a skill (Python)
```python
from xpedition_manager import generate_skill

# Claude Code skill folder (SKILL.md + references/)
generate_skill(output="./skills/xpedition-aom/")

# Also emit a Cursor/Copilot-style markdown doc
generate_skill(output="./skills/xpedition-aom/", formats=("claude", "markdown"), overwrite=True)
```

### Generate a skill (command line)
```bash
# Recommended: install into ~/.claude/skills/ + auto-refresh hook (see above)
xpedition-skill --install

# Or generate into a specific project folder instead
xpedition-skill --output ./skills/xpedition-aom/
# or
python -m xpedition_manager --output ./skills/xpedition-aom/
```

This produces:
```
skills/xpedition-aom/
├── SKILL.md                        # entry point + how to search (drop into .claude/skills/)
└── references/
    ├── progids.md                  # ProgID → TypeLib map with object/method/enum counts
    ├── api-index.tsv               # ONE grep-able line per symbol: symbol⇥kind⇥signature⇥ref
    └── objects/
        └── <progid>/
            ├── IMGCPCBDocument.md   # per-object: full method signatures + properties
            ├── ...
            └── enums.md             # that library's enum constants and values
```

**How an agent uses it:** the full surface is thousands of methods, so it is
*indexed for search* rather than dumped inline. The agent greps
`references/api-index.tsv` once to locate a symbol (e.g. `GetNets`,
`CurrentUnit`) and get its exact signature, then opens only the one
`references/objects/<progid>/<Object>.md` file it needs. The whole reference is
a few MB of text but costs almost nothing to search.

**Note:** The API is read from the *registered* type libraries, so Xpedition
does **not** need to be running or licensed to generate a skill — it only needs
to be installed on the machine.


