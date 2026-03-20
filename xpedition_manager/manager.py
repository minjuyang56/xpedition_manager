'''
xpedition-manager

(c) 2025 Siemens Industry Software Inc. & Minju Yang

This software is the property of Siemens Industry Software Inc. and/or
its affiliates ("SISW") and is provided by Minju Yang for internal use
or evaluation purposes only.

Author: Minju Yang <minju.yang@siemens.com>

This script was developed by Minju Yang while working at SISW.
It may not be redistributed, published, or disclosed outside of Siemens
without prior written permission.

This software is NOT officially supported by Siemens.
It is provided "as is", without warranty of any kind, either express or
implied, including but not limited to the warranties of merchantability,
fitness for a particular purpose, or non-infringement.

Use of this software is subject to the applicable Siemens internal
policies and licensing terms.
'''
from win32com.client import gencache, DispatchWithEvents, Dispatch
import pythoncom
from win32com import client
import os
import shutil
import tempfile


class XpeditionManager:
    def __init__(self):
        self.release_env_server = None
        self.license_server = None
        self.pcb_app = None
        self.pcb_doc = None
        self.design_app = None
        self.constraints_auto = None

    def _try_dispatch(self, prog_id):
        try:
            return gencache.EnsureDispatch(prog_id)
        except Exception as e:
            msg = str(e)
            # If gen_py cache is corrupted, clear it and retry once
            if "CLSIDToClassMap" in msg or "CLSIDToPackageMap" in msg:
                try:
                    import win32com as _win32com
                    gen_py_path = getattr(_win32com, "__gen_path__", None) or os.path.join(tempfile.gettempdir(), "gen_py")
                    if os.path.exists(gen_py_path):
                        shutil.rmtree(gen_py_path, ignore_errors=True)
                        print(f"Cleared corrupted gen_py cache: {gen_py_path}. Retrying...")
                    return gencache.EnsureDispatch(prog_id)
                except Exception as e2:
                    print(f"EnsureDispatch retry failed for {prog_id}: {e2}. Trying Dispatch...")
            else:
                print(f"EnsureDispatch failed for {prog_id}: {e}. Trying Dispatch...")
            try:
                return Dispatch(prog_id)
            except Exception as e3:
                print(f"Dispatch also failed for {prog_id}: {e3}.")

    def set_release_env_server(self):
        try:
            self.release_env_server = self._try_dispatch("MGCPCBReleaseEnvironmentlib.MGCPCBReleaseEnvServer")
            if self.release_env_server:
                self.release_env_server.SetEnvironment("")
                print("Release environment server initialized.")
        except Exception as e:
            print(f"Error initializing release environment server: {e}")

    def set_license_server(self):
        try:
            key = self.pcb_doc.Validate(0)
            self.license_server = self._try_dispatch("MGCPCBAutomationLicensing.Application")
            if self.license_server:
                license_token = self.license_server.GetToken(key)
                self.pcb_doc.Validate(license_token)
                print("License server initialized.")
        except Exception as e:
            print(f"Error initializing license server: {e}")

    def set_pcb_app(self):
        try:
            self.pcb_app = self._try_dispatch("MGCPCB.ExpeditionPCBApplication")
            if self.pcb_app:
                print("Xpedition PCB application initialized.")
        except Exception as e:
            print(f"Error initializing PCB application: {e}")

    def set_pcb_app_by_pid(self, pid):
        try:
            rot = pythoncom.GetRunningObjectTable()
            enum = rot.EnumRunning()

            while True:
                monikers = enum.Next(1)
                if not monikers:
                    break
                moniker = monikers[0]
                bind_ctx = pythoncom.CreateBindCtx()
                name = moniker.GetDisplayName(bind_ctx, None)

                if name == f"!ExpeditionPCBApplication:{pid}":
                    print(f"{name} was found.")
                    com_obj = rot.GetObject(moniker)
                    self.pcb_app = self._try_dispatch(com_obj.QueryInterface(pythoncom.IID_IDispatch))
        except Exception as e:
            print(f"Error initializing Layout application: {e}")

    def GetInstance(self, moniker):
        return client.Dispatch(moniker.QueryInterface(pythoncom.IID_IDispatch))

    def set_pcb_doc(self):
        try:
            if self.pcb_app:
                self.pcb_doc = self.pcb_app.ActiveDocument
                print("Xpedition PCB Document initialized.")
        except Exception as e:
            print(f"Error initializing PCB Document: {e}")

    def set_design_app(self):
        try:
            self.design_app = self._try_dispatch("ViewDraw.Application")
            if self.design_app:
                print("Xpedition Design application initialized.")
        except Exception as e:
            print(f"Error initializing Design application: {e}")

    def set_design_app_by_pid(self, pid):
        try:
            rot = pythoncom.GetRunningObjectTable()
            enum = rot.EnumRunning()

            while True:
                monikers = enum.Next(1)
                if not monikers:
                    break
                moniker = monikers[0]
                bind_ctx = pythoncom.CreateBindCtx()
                name = moniker.GetDisplayName(bind_ctx, None)

                if name == f"!Viewdraw.PID {pid}":
                    print(f"{name} was found.")
                    com_obj = rot.GetObject(moniker)
                    self.design_app = self._try_dispatch(com_obj.QueryInterface(pythoncom.IID_IDispatch))
        except Exception as e:
            print(f"Error initializing Design application: {e}")

    def set_design_doc(self):
        try:
            self.design_doc = self.design_app.ActiveDocument
            if self.design_app:
                print("Xpedition Design Document initialized.")
        except Exception as e:
            print(f"Error initializing Design Document: {e}")

    def get_active_view(self):
        try:
            self.design_Active_view = self.design_app.ActiveView
            if self.design_Active_view:
                print("Xpedition Design Active View initialized.")
            return self.design_Active_view
        except Exception as e:
            print(f"Error initializing Design Document: {e}")

    def set_constraints_auto(self):
        try:
            self.constraints_auto = self._try_dispatch("ConstraintsAuto")
            if self.constraints_auto:
                print("ConstraintsAuto initialized.")
        except Exception as e:
            print(f"Error initializing ConstraintsAuto: {e}")

    def set_release_environment(self):
        if self.release_env_server is not None:
            self.release_env_server.SetEnvironment("")
            print("Release environment set.")
        else:
            print("Release environment server not initialized.")

    def set_command_listener(self):
        try:
            self.command_listener = self.pcb_app.Gui.CommandListener
            print(self.pcb_app.Gui.CommandListener)
            print("Command listener initialized.", self.pcb_app.Gui.CommandListener)
        except Exception as e:
            print(f"Error initializing Command listener: {e}")

    def set_event_handler(self, listener, handler_cls):
        try:
            self.pcb_dispatched_event_com = DispatchWithEvents(listener, handler_cls)
            print("Event handler initialized")
        except Exception as e:
            print(f"Error initializing Event handler: {e}")

    def validate_pcb(self):
        key = self.pcb_doc.Validate(0)
        license_token = self.license_server.GetToken(key)
        self.pcb_doc.Validate(license_token)

    def validate_cm(self):
        seed = self.constraints_auto.Validate(0)
        self.constraints_auto.Validate(seed)
        return self.constraints_auto

    def cleanup(self):
        # Release documents before applications to avoid double-release issues
        for attr in ["pcb_doc", "design_doc", "pcb_app", "design_app", "constraints_auto", "command_listener", "pcb_dispatched_event_com"]:
            setattr(self, attr, None)
        print("All COM references released.")

    def initialize_constraint_auto(self):
        self.set_release_env_server()
        self.set_constraints_auto()
        self.validate_cm()

    # Actual environment setting method
    def initialize_pcb(self, pid=None):
        self.set_release_env_server()
        if pid is None:
            self.set_pcb_app()
        else:
            self.set_pcb_app_by_pid(pid)
        self.set_pcb_doc()
        self.set_license_server()
        self.initialize_constraint_auto()

    def initialize_design(self, pid=None):
        self.set_release_env_server()
        if pid is None:
            self.set_design_app()
        else:
            self.set_design_app_by_pid(pid)
        self.set_design_doc()
        self.initialize_constraint_auto()

    def initialize_both(self):
        self.set_release_env_server()
        self.set_design_app()
        self.set_design_doc()
        self.set_pcb_app()
        self.set_pcb_doc()
        self.set_license_server()
        self.validate_pcb()
        self.initialize_constraint_auto()
        self.pcb_doc = None
        self.design_app = None
        self.constraints_auto = None
        self.command_listener = None
        self.event_handler = None
