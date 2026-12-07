import os
import sys
import webbrowser

def have_firefox( ):
    """Check if any variant of Firefox will be used.  ``False`` when no
    browser can be found: ``webbrowser.get()`` raised there, so an iclean
    task on a machine with no display failed while building its GUI, before
    ``BokehAppContext.show`` could say why (2026-12-03)."""
    try:
        browser = webbrowser.get()
    except webbrowser.Error:
        return False
    firefox_indicators = ['firefox', 'mozilla']
    return any(indicator in browser.name.lower() for indicator in firefox_indicators)


def tab_unreachable_reason( environ=None, platform=None ):
    """Why a browser tab opened from this process would not reach the user,
    or ``None`` when one can be opened.

    An app shown in a tab (the visplot and iclean tasks) saves its page as a
    local file, opens it with ``webbrowser`` on *this* machine and talks to it
    over a websocket on 127.0.0.1, so the browser must run here.  Where it
    does not -- a JupyterHub kernel, a Linux machine with no display (ssh
    without X forwarding) -- nothing would open and the task would wait for
    ever on a page nobody sees (requests have no wall-clock timeout, issue
    #35), so the task stops at once instead (2026-12-02).  ``BROWSER`` set
    (Python's own ``webbrowser`` override) skips the display check.
    """
    env = os.environ if environ is None else environ
    plat = sys.platform if platform is None else platform
    if env.get('JUPYTERHUB_API_URL') or env.get('JUPYTERHUB_SERVICE_PREFIX'):
        return ("this kernel runs on a JupyterHub server, so a browser tab "
                "opened from it cannot reach your browser")
    if plat.startswith('linux') and not (env.get('DISPLAY') or env.get('WAYLAND_DISPLAY')
                                         or env.get('BROWSER')):
        return ("this machine has no display (DISPLAY and WAYLAND_DISPLAY are "
                "not set), so no browser tab can be opened here")
    return None


def tab_unreachable_message( reason, app='this application' ):
    """The error a task raises when ``tab_unreachable_reason()`` says no."""
    return (f"{app} cannot be shown in a browser tab: {reason}.\n"
            "  * In a notebook, show it in the cell instead, e.g. "
            "vp = visplot.notebook(ms=...); vp.show()\n"
            "  * To work with data on a remote machine, run it on your own "
            "machine with kernel_name= (a cubevis remote session)\n"
            "  * Over ssh, forward X (ssh -X) so a browser can open\n"
            "  * If a browser can in fact be opened here, set BROWSER to it")
