import logging
import subprocess
import threading

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from ks_includes.screen_panel import ScreenPanel

# Root helper installed by the Meltbian image. sudoers allows only this
# helper without arguments and with "--status".
HELPER = "/usr/local/sbin/user-set-password"
MIN_LEN = 8


def password_entry():
    entry = Gtk.Entry(hexpand=True, visibility=False)
    entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    return entry


class Panel(ScreenPanel):
    """Set the password of the printer user. Asks for the current password if one is set."""

    def __init__(self, screen, title):
        title = title or _("Password")
        super().__init__(screen, title)

        self.has_password = None  # None: status not known yet
        self.busy = False

        self.status = Gtk.Label(hexpand=True, wrap=True, justify=Gtk.Justification.CENTER)
        self.status.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)

        self.current = password_entry()
        self.new = password_entry()
        self.repeat = password_entry()
        self.entries = (self.current, self.new, self.repeat)
        for entry in self.entries:
            entry.connect("touch-event", self._screen.show_keyboard)
            entry.connect("button-press-event", self._screen.show_keyboard)
        self.repeat.connect("activate", self.save)

        self.current_label = Gtk.Label(label=_("Current"), xalign=0)
        # Shown only when a password is set. no_show_all keeps show_all()
        # (for example from the on-screen keyboard) from showing the row.
        for widget in (self.current_label, self.current):
            widget.set_no_show_all(True)

        self.show_btn = self._gtk.Button(None, _("Show"), "color2")
        self.show_btn.connect("clicked", self.toggle_visibility)
        self.save_btn = self._gtk.Button("complete", _("Save"), "color3")
        self.save_btn.connect("clicked", self.save)
        self.save_btn.set_sensitive(False)

        grid = Gtk.Grid(column_spacing=10, row_spacing=5)
        grid.attach(self.current_label, 0, 0, 1, 1)
        grid.attach(self.current, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label=_("New"), xalign=0), 0, 1, 1, 1)
        grid.attach(self.new, 1, 1, 1, 1)
        grid.attach(Gtk.Label(label=_("Repeat"), xalign=0), 0, 2, 1, 1)
        grid.attach(self.repeat, 1, 2, 1, 1)

        buttons = Gtk.Box(spacing=5, hexpand=True, homogeneous=True)
        buttons.add(self.show_btn)
        buttons.add(self.save_btn)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5, valign=Gtk.Align.CENTER)
        box.add(self.status)
        box.add(grid)
        box.add(buttons)
        self.content.add(box)

        self._set_status(_("Checking password status..."))

    def activate(self):
        self._clear()
        self._query_status()

    def deactivate(self):
        # Do not keep passwords in the widgets after the panel closes.
        self._screen.remove_keyboard()
        self._clear()

    # UI helpers

    def _set_status(self, text):
        self.status.set_label(text)

    def _clear(self):
        for entry in self.entries:
            entry.set_text("")
            entry.set_visibility(False)

    def _show_current(self, show):
        self.current_label.set_visible(show)
        self.current.set_visible(show)

    def toggle_visibility(self, widget):
        visible = not self.new.get_visibility()
        for entry in self.entries:
            entry.set_visibility(visible)

    # Status

    def _query_status(self):
        threading.Thread(target=self._status_worker, daemon=True).start()

    def _status_worker(self):
        try:
            r = subprocess.run(
                ["sudo", "-n", HELPER, "--status"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            result = r.stdout.strip() if r.returncode == 0 else None
            if result is None:
                logging.error(f"password: status check failed: {r.stderr.strip()}")
        except Exception:
            logging.exception("password: status check failed")
            result = None
        GLib.idle_add(self._status_done, result)

    def _status_done(self, result):
        if result not in ("set", "unset"):
            self.has_password = None
            self._show_current(False)
            self.save_btn.set_sensitive(False)
            self._set_status(_("Password change is not available on this system."))
            return False
        self.has_password = result == "set"
        self._show_current(self.has_password)
        self.save_btn.set_sensitive(not self.busy)
        if self.has_password:
            self._set_status(_("Enter the current password and the new password."))
        else:
            self._set_status(_("No password is set. Enter a new password."))
        return False

    # Save

    def save(self, *args):
        if self.busy or self.has_password is None:
            return
        self._screen.remove_keyboard()
        new = self.new.get_text()
        if len(new) < MIN_LEN:
            self._set_status(_("The new password must have at least %d characters.") % MIN_LEN)
            return
        if new != self.repeat.get_text():
            self._set_status(_("The new passwords do not match."))
            return
        current = self.current.get_text() if self.has_password else ""
        if self.has_password and not current:
            self._set_status(_("Enter the current password."))
            return

        self.busy = True
        self.save_btn.set_sensitive(False)
        self._set_status(_("Saving..."))
        threading.Thread(target=self._save_worker, args=(current, new), daemon=True).start()

    def _save_worker(self, current, new):
        # Passwords go to the helper on stdin only. Never log them.
        try:
            r = subprocess.run(
                ["sudo", "-n", HELPER],
                input=f"{current}\n{new}\n",
                capture_output=True,
                text=True,
                timeout=30,
            )
            ok = r.returncode == 0
            message = r.stderr.strip()
        except Exception as e:
            logging.error(f"password: helper failed: {type(e).__name__}")
            ok = False
            message = ""
        GLib.idle_add(self._save_done, ok, message)

    def _save_done(self, ok, message):
        self.busy = False
        self._clear()
        if ok:
            self.has_password = True
            self._show_current(True)
            self._set_status(_("Password changed."))
            self._screen.show_popup_message(_("Password changed."), level=1)
        else:
            self._set_status(message or _("Password not changed."))
        self.save_btn.set_sensitive(self.has_password is not None)
        return False
