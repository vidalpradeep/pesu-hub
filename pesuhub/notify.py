"""Windows toast notifications without extra packages (uses built-in PowerShell)."""
import subprocess
import sys
from xml.sax.saxutils import escape

APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def toast(title: str, message: str, url: str = "http://127.0.0.1:5057/"):
    if sys.platform != "win32":
        print(f"[notify] {title}: {message}")
        return
    xml = (f'<toast activationType="protocol" launch="{escape(url)}"><visual><binding template="ToastGeneric">'
           f"<text>{escape(title[:120])}</text><text>{escape(message[:240])}</text>"
           f"</binding></visual></toast>")
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        "$x.LoadXml($env:PESU_TOAST_XML);"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show("
        "[Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    import os
    env = dict(os.environ, PESU_TOAST_XML=xml)
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                         env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:  # never let a notification failure break the app
        print("notify failed:", e)
