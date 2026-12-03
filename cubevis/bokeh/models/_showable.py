import logging
import inspect
import concurrent.futures
from bokeh.models.layouts import LayoutDOM
from bokeh.models.ui import UIElement
from bokeh.core.properties import Instance, String

from bokeh.io import curdoc
from .. import BokehInit
from ...utils import is_colab

logger = logging.getLogger(__name__)

class Showable(LayoutDOM,BokehInit):
    """Wrap a UIElement to make any Bokeh UI component showable with show()

    This class works by acting as a simple container that delegates to its UI element.
    For Jupyter notebook display, use show(showable) - automatic display via _repr_mimebundle_
    is not reliably supported by Bokeh's architecture.
    """

    ### _usage_mode is needed to prevent mixing "bokeh.plotting.show(showable)" with
    ### "showable.show( )" or just evaluating "showable". This is required because the
    ### latter use "bokeh.embed.components" to create the HTML that is rendered while
    ### "bokeh.plotting.show(showable)" uses internal Bokeh rendering that is
    ### incompatable with "bokeh.embed.components" usage. For this reason, the user
    ### can use either one, but not both.
    _usage_mode = None

    @property
    def document(self):
        """Get the document this model is attached to."""
        return getattr(self, '_document', None)

    @document.setter
    def document(self, doc):
        """
        Intercept when Bokeh tries to attach us to a document.
        This is called by bokeh.plotting.show() when it adds us to a document.
        """

        def get_caller_class_name(frame):
            """Attempt to find the name of the class the calling method belongs to."""
            # Check if 'self' is in the caller's local variables (conventional for instance methods)
            if 'self' in frame.f_locals:
                return frame.f_locals['self'].__class__.__name__
            # Check for 'cls' (conventional for class methods)
            elif 'cls' in frame.f_locals:
                return frame.f_locals['cls'].__name__
            else:
                # It might be a regular function or static method without explicit 'self'/'cls'
                return None

        # Allow None (detaching from document) without any further checking
        if doc is None:
            self._document = None
            return

        from bokeh.io.state import curstate
        state = curstate( )

        # Validate environment (only one OUTPUT mode)
        active_modes = []
        if state.file: active_modes.append('file')
        if state.notebook: active_modes.append('notebook')

        # only allow a single GUI to be displayed since there is a backend
        # this could be relaxed if the backend can manage events from two
        # different GUIs
        if len(active_modes) > 1:
            raise RuntimeError(
                f"{self.__class__.__name__} can only be displayed in a single Bokeh\n"
                f"display mode. Either file or notebook, but not both."
            )

        # A notebook output has no height of its own, so a notebook GUI needs
        # a fixed height; its width is either fixed ('fixed') or the cell's
        # ('stretch_width', 2026-12-02: a fixed 1200 px is wider than a
        # default JupyterLab output, ~1170 px at a 1600 px window, and the
        # right of the GUI was cut off).  This selects between the notebook
        # dimensions and the default browser dimensions based on the Bokeh
        # output that has been selected.
        nb_mode = self._display_config['notebook']['mode']
        if 'notebook' in active_modes and nb_mode == 'fixed':
            self.sizing_mode = None
            self.width = self._display_config['notebook']['width']
            self.height = self._display_config['notebook']['height']
        elif 'notebook' in active_modes and nb_mode == 'stretch_width':
            self.sizing_mode = 'stretch_width'
            self.width = None
            self.height = self._display_config['notebook']['height']
        else:
            self.sizing_mode = self._display_config['browser']['mode']
            self.width = self._display_config['browser']['width']
            self.height = self._display_config['browser']['height']

        # Now set the document
        self._document = doc

        # Start backend if needed
        if not hasattr(self, '_backend_started') or not self._backend_started:
            logger.debug( "Showable.document: starting backend" )
            self._start_backend(deregister_after=False)
            self._backend_started = True

    def to_serializable(self, *args, **kwargs):
        if self._display_context:
            self._display_context.on_to_serializable( )

        # Call parent's to_serializable
        return super().to_serializable(*args, **kwargs)

    def __init__( self, ui_element=None, backend_func=None,
                  result_retrieval=None,
                  notebook_width=1200, notebook_height=800,
                  notebook_sizing='fixed',
                  display_context=None,
                  **kwargs ):
        logger.debug(f"\tShowable::__init__(ui_element={type(ui_element).__name__ if ui_element else None}, {kwargs}): {id(self)}")
        # notebook_sizing: 'fixed' (notebook_width x notebook_height) or
        # 'stretch_width' (the cell's width, notebook_height high).
        if notebook_sizing not in ('fixed', 'stretch_width'):
            raise ValueError(f"notebook_sizing must be 'fixed' or 'stretch_width', not {notebook_sizing!r}")

        self._backend_started = False
        self._display_context = display_context
        # set_companion(): a second output shown with the GUI in a notebook
        self._companion = None

        # Set default sizing if not provided
        sizing_params = {'sizing_mode', 'width', 'height'}
        provided_sizing_params = set(kwargs.keys()) & sizing_params
        if not provided_sizing_params:
            kwargs['sizing_mode'] = 'stretch_both'

        # CRITICAL FIX: Don't call _ensure_in_document during __init__
        # Let Bokeh handle document management through the normal flow
        super().__init__(**kwargs)

        # Set the UI element
        if ui_element is not None:
            self.ui = ui_element

        # Keep track of defaults based on display mode
        ### self._notebook_width = notebook_width
        ### self._notebook_height = notebook_height
        ### self._notebook_sizing = notebook_sizing  # 'fixed' or 'stretch'
        self._display_config = {
            'notebook': { 'mode': notebook_sizing, 'width': notebook_width, 'height': notebook_height },
            'browser': { 'mode': self.sizing_mode, 'width': self.width, 'height': self.height }
        }

        # Set the function to be called upon display
        if backend_func is not None:
            self._backend_startup_callback = backend_func
        # function to be called to fetch the Showable GUI
        # result (if one is/will be available)...
        self._result_retrieval = result_retrieval

        self._notebook_rendering = None

        # BokehAppContext associated with this Showable.
        self._app_context = None

    ui = Instance(UIElement, help="""
    A UI element, which can be plots, layouts, widgets, or any other UIElement.
    """)
    ###
    ### when 'disabled' is set to true, this message should be displayed over
    ### a grey-obscured GUI...
    ###
    ### May need to adjust message formatting to allow for more flexiblity,
    ### i.e. all of the message does not need to be in big green print. May
    ### need to allow something like:
    ###
    ###   <div style="font-size: 24px; font-weight: bold; color: #4CAF50; margin-bottom: 10px;">
    ###      Interaction Complete ✓
    ###   </div>
    ###   <div style="font-size: 14px; color: #666;">
    ###      You can now close this GUI or continue working in your notebook
    ###   </div>
    ###
    ### currently the message is displayed in showable.ts like:
    ###
    ###   <div style="font-size: 24px; font-weight: bold; color: #4CAF50; margin-bottom: 10px;">
    ###      ${this.model.disabled_message}
    ###   </div>
    ###
    disabled_message = String(default="Interaction Complete ✓", help="""
    Message to show when disabled
    """)

    # FIXED: Remove the children property override
    # Let LayoutDOM handle its own children management
    # The TypeScript side will handle the UI element rendering

    def _sphinx_height_hint(self):
        """Delegate height hint to the wrapped UI element"""
        logger.debug(f"\tShowable::_sphinx_height_hint(): {id(self)}")
        if self.ui and hasattr(self.ui, '_sphinx_height_hint'):
            return self.ui._sphinx_height_hint()
        return None

    def _ensure_in_document(self):
        """Ensure this Showable is in the current document"""
        from bokeh.io import curdoc
        current_doc = curdoc()

        # FIXED: More careful document management
        # Only add to document if we're not already in the right one
        if self.document is None:
            current_doc.add_root(self)
            logger.debug(f"\tShowable::_ensure_in_document(): Added {id(self)} to document {id(current_doc)}")
        elif self.document is not current_doc:
            # Remove from old document first
            if self in self.document.roots:
                self.document.remove_root(self)
            current_doc.add_root(self)
            logger.debug(f"\tShowable::_ensure_in_document(): Moved {id(self)} to document {id(current_doc)}")

        # NOTE: Backend is intentionally NOT started here.
        # show() delegates to _get_notebook_html() for that.
        # The document setter handles it for the bokeh.plotting.show() path.

    def get_future(self, callback=None):
        """Return the future that will hold this Showable's GUI result.

        This is the *live* future owned by the application backend, not a
        wrapper around it, so it is already done by the time the user stops
        the application. Wrapping it in a second future submitted to a thread
        pool meant the wrapper was never done on the first call, and it parked
        a pool worker for the lifetime of the session.

        Args:
            callback: optional single-argument callable, invoked with the result
                once it is available. It runs on whichever thread completes the
                future, which in a notebook is a background thread with no
                associated cell, so ``print()`` from it will not appear in the
                notebook. Write to an ``ipywidgets.Output`` created in the
                displaying cell, or push the value through the application's
                own comm channel, instead.

        Raises:
            RuntimeError: if this Showable produces no result, or if the backend
                has not been started yet so there is nothing to wait on.
        """
        if self._result_retrieval is None:
            raise RuntimeError(
                f"{self.name if self.name else 'this showable'} does not return a result"
            )

        future = self._result_retrieval( )

        if callback is not None:
            if not callable(callback):
                raise ValueError("result callback must be callable")

            def _invoke(f):
                if f.cancelled( ):
                    return
                try:
                    result = f.result( )
                except Exception:
                    ### concurrent.futures swallows exceptions raised inside a done
                    ### callback into its own logger, which is invisible in a
                    ### notebook. Log it somewhere it will actually be seen.
                    logger.exception(
                        "\tShowable::get_future(): backend task failed; result callback skipped"
                    )
                    return
                try:
                    callback(result)
                except Exception:
                    logger.exception("\tShowable::get_future(): result callback raised")

            future.add_done_callback(_invoke)

        return future

    def get_result(self, default=None, timeout=None):
        """Return the GUI result if it is available, otherwise ``default``.

        Args:
            default: value returned when no result is available yet.
            timeout: ``None`` or ``0`` (the default) polls and returns
                immediately. A positive number of seconds blocks for up to that
                long before giving up and returning ``default``.

        Note:
            Do not block indefinitely on the kernel's main thread while the
            application is using the Jupyter comm transport: comm messages are
            dispatched by that thread, so the stop message that resolves this
            future could never arrive and the call would deadlock. A bounded
            ``timeout`` is safe.
        """
        if self._result_retrieval is None:
            raise RuntimeError(
                f"{self.name if self.name else 'this showable'} does not return a result"
            )

        try:
            future = self._result_retrieval( )
        except RuntimeError:
            ### backend has not been started, so there is no future to wait on
            logger.debug(f"\tShowable::get_result(): no result future yet: {id(self)}")
            return default

        if future is None:
            return default

        if not timeout:
            return future.result( ) if future.done( ) else default

        if not isinstance(future, concurrent.futures.Future):
            raise TypeError(
                f"a timeout requires a concurrent.futures.Future, but the backend "
                f"supplied a {type(future).__name__}. Context.execute( ) returns an "
                f"asyncio.Task in ASYNC_TASK mode and a bare value in SYNC mode; "
                f"only THREAD mode yields a Future."
            )

        try:
            return future.result(timeout)
        except concurrent.futures.TimeoutError:
            return default

    def _deregister(self):
        if self._app_context is not None:
            BokehInit.clear_app_context(self._app_context)
            # remove_root on app_context no longer needed — _get_notebook_html
            # clears all roots before each serialization
            self._app_context = None
        if self.document is not None:
            try:
                self.document.remove_root(self)
            except ValueError:
                pass

    def _start_backend(self, deregister_after=False):
        """Hook to start backend services when showing"""
        # Override this in subclasses or set a callback
        if self._backend_started:
            logger.debug('Showable._start_backend: backend already started, skipping')
            return

        self._backend_started = True

        if hasattr(self, '_backend_startup_count'):
            ### backend has already been started
            ### must figure out what is the proper way to handle this case
            logger.debug(f"\tShowable::_start_backend(): backend already started for {id(self)} [{self._backend_startup_count}]")
            self._backend_startup_count += 1
            return

        # Serialization is complete at this point
        # Capture the context that owns this Showable right now, before
        # anything else can push/pop the context stack
        self._app_context = BokehInit.get_app_context( )
        ## Preflight callables are called before backend startup
        ## Importantly, these functions MUST be called in the main thread
        self._app_context.run_preflight_callables()

        if hasattr(self, '_backend_startup_callback'):
            try:
                self._backend_startup_callback()
                logger.debug(f"\tShowable::_start_backend(): Executed startup callback for {id(self)}")
                self._backend_startup_count = 1
            except Exception as e:
                logger.error(f"\tShowable::_start_backend(): Error in startup callback: {e}")

        logger.debug(
            "Showable::_start_backend(): Calling deregister for context %s (id=%s)",
            self._app_context,
            id(self)
        )

        # Serialization is complete and backend is launched — safe to deregister now
        if deregister_after:
            self._deregister()

    def set_backend_startup_callback(self, callback):
        """Set a callback to be called when show() is invoked"""
        if not callable(callback):
            raise ValueError("Backend startup callback must be callable")
        self._backend_startup_callback = callback
        logger.debug(f"\tShowable::set_backend_startup_callback(): Set callback for {id(self)}")

    def _stop_backend(self):
        """Hook to stop backend services - override in subclasses"""
        if hasattr(self, '_backend_cleanup_callback'):
            try:
                self._backend_cleanup_callback()
                logger.debug(f"\tShowable::_stop_backend(): Executed cleanup callback for {id(self)}")
            except Exception as e:
                logger.error(f"\tShowable::_stop_backend(): Error in cleanup callback: {e}")

        logger.debug(f"\tShowable::_stop_backend(): Backend cleanup hook called for {id(self)}")

    def set_backend_cleanup_callback(self, callback):
        """Set a callback to be called when cleaning up backend"""
        if not callable(callback):
            raise ValueError("Backend cleanup callback must be callable")
        self._backend_cleanup_callback = callback
        logger.debug(f"\tShowable::set_backend_cleanup_callback(): Set callback for {id(self)}")

    def __del__(self):
        """Cleanup when Showable is destroyed"""
        if hasattr(self, '_backend_startup_callback') and self._backend_startup_callback:
            self._stop_backend()

    def _get_notebook_html(self, start_backend=True):
        """
        Common logic for generating HTML in notebook environments.
        Returns the HTML string to display, or None if not in a notebook.
        """
        from bokeh.embed import components, json_item
        from bokeh.io import curdoc
        from bokeh.io.state import curstate
        from bokeh.resources import CDN
        import sys
        import json as json_lib

        logger.debug( "Showable._get_notebook_html: beginning purge of all document contents in Showable(%s)", self )

        # Purge ALL existing roots from the shared notebook document before
        # adding ours. In a non-server notebook, curdoc() persists across cells
        # and accumulates stale roots from previous app instances.
        current_doc = curdoc()
        for root in list(current_doc.roots):
            try:
                current_doc.remove_root(root)
            except Exception:
                pass

        state = curstate()

        if not state.notebook:
            return None

        if self.ui is None:
            return '<div style="color: red; padding: 10px; border: 1px solid red;">Showable object with no UI set</div>'

        if self._display_context:
            self._display_context.on_show()

        if self._notebook_rendering:
            # Return a lightweight reference instead of re-rendering the full GUI
            # (two copies of one app on a page share its one bridge comm).  The
            # kernel cannot tell whether the first copy is still on the page: a
            # reload of a notebook not saved since then leaves none.  So say how
            # to show it again (show(redisplay=True), 2026-11-25).
            return f'''
            <div style="padding: 10px; background: #f0f8f0; border-left: 4px solid #4CAF50; margin: 5px 0;">
                <strong>→ GUI active above</strong>
                <small style="color: #666; display: block; margin-top: 5px;">
                    Not there (e.g. after reloading the page)? Use <code>.show(redisplay=True)</code>
                    to show the running session here. &nbsp;Showable ID: {self.id[-8:]} | Backend: Running
                </small>
            </div>
            '''

        if is_colab( ):
            # Get all JS paths from the existing function
            # This returns paths in the correct order:
            # [casalib, bokeh-core, bokeh-widgets, bokeh-tables, cubevisjs]
            from cubevis.bokeh import get_bokeh_js_paths
            js_paths = get_bokeh_js_paths( )

            # Build script tags for all libraries in order
            all_scripts = '\n'.join([
                f'<script type="text/javascript" src="{url}"></script>'
                for url in js_paths
            ])

            # Use json_item approach which is more reliable in iframes
            item = json_item(self, target=f"bokeh-{self.id}")
            item_json = json_lib.dumps(item)

            # Build complete HTML with proper loading sequence
            # get_bokeh_js_paths() already returns libs in the correct order:
            # 1. casalib (third-party libs for CustomJS)
            # 2. bokeh-core
            # 3. bokeh-widgets
            # 4. bokeh-tables
            # 5. cubevisjs (custom Bokeh models)
            html = f'''
            {f'<link href="{CDN.css_files[0]}" rel="stylesheet" type="text/css">' if CDN.css_files else ""}
            <div id="bokeh-{self.id}" class="bk-root"></div>
            {all_scripts}
            <script type="text/javascript">
            (function() {{
                var item = {item_json};

                function embedWhenReady() {{
                    // Check if all required libraries are loaded
                    if (typeof Bokeh !== 'undefined' && Bokeh.embed) {{
                        var target = document.getElementById("bokeh-{self.id}");
                        if (target) {{
                            try {{
                                Bokeh.embed.embed_item(item);
                                console.log("Bokeh plot embedded successfully");
                            }} catch(e) {{
                                console.error("Error embedding Bokeh plot:", e);
                            }}
                        }} else {{
                            console.error("Target element not found");
                            setTimeout(embedWhenReady, 50);
                        }}
                    }} else {{
                        setTimeout(embedWhenReady, 50);
                    }}
                }}

                if (document.readyState === 'loading') {{
                    document.addEventListener('DOMContentLoaded', embedWhenReady);
                }} else {{
                    embedWhenReady();
                }}
            }})();
            </script>
            '''

            if start_backend:
                self._start_backend(deregister_after=True)

            self._notebook_rendering = html
            return html
        else:
            # In Jupyter Lab/Classic, use components() as before -- but wait for
            # BokehJS and cubevisjs before embedding (_wait_for_bokehjs).
            script, div = components(self)
            script = _wait_for_bokehjs(script, self.__class__)
            if start_backend:
                logger.debug( "Showable._get_notebook_html: starting backend" )
                self._start_backend()
            self._notebook_rendering = f'{script}\n{div}'
            return self._notebook_rendering

    def set_companion(self, companion):
        """A second output shown with the GUI in a notebook cell, just before
        it (notebook_state_design.md, "companion output"): ``companion()``
        returns ``(bundle, display_id)`` -- a raw mime bundle the app keeps
        current with ``update_display`` -- or ``None`` for none.  It is what a
        saved notebook shows where the GUI was (a snapshot of its last view)
        and what the app reads back; the GUI hides it while it runs."""
        self._companion = companion

    def _display_companion(self):
        if self._companion is None:
            return
        try:
            got = self._companion()
            if got:
                from IPython.display import display
                bundle, display_id = got
                display(bundle, raw=True, display_id=display_id)
        except Exception:
            logger.warning("Showable: the companion output was not shown", exc_info=True)

    def _repr_mimebundle_(self, include=None, exclude=None):
        """
        MIME bundle representation for Jupyter display.

        This is called by Bokeh's show() function and IPython's display system.
        By implementing this, we ensure consistent display whether the object
        is displayed via:
        - Automatic display (just evaluating the object)
        - IPython display(showable)
        - Bokeh show(showable)
        - showable.show()
        """
        if self.__class__._usage_mode is None:
            self.__class__._usage_mode = "custom"
        from bokeh.io.state import curstate
        state = curstate()

        self._ensure_in_document()

        if state.notebook:
            html = self._get_notebook_html(start_backend=True)
            if html:
                self._display_companion()
                return {
                    'text/html': html
                }

        # Fall back to default Bokeh behavior for non-notebook environments
        # Return None to let Bokeh handle it
        return None

    def show(self, start_backend=True, redisplay=False):
        """Explicitly show this Showable using inline display in Jupyter.

        ``redisplay=True`` (notebook, after the first show): show the running
        session again in this cell's output -- for a page reloaded when the
        notebook had not been saved since the first show, which leaves the GUI's
        output gone while the session runs on in the kernel.  The new copy
        takes the session (JupyterLab comm transport, JC-1); one still on the
        page stops getting the session's updates."""
        if self.__class__._usage_mode is None:
            self.__class__._usage_mode = "custom"

        from bokeh.io.state import curstate

        state = curstate()

        if state.notebook and redisplay and self._notebook_rendering:
            self._redisplay()
            return

        if state.notebook:
            # In Jupyter, display directly using IPython.display
            from IPython.display import display, HTML

            # Ensure document registration WITHOUT triggering backend start.
            # _get_notebook_html will call _start_backend() itself, AFTER
            # components() has rendered — matching what _repr_mimebundle_ does.
            self._ensure_in_document()

            html = self._get_notebook_html(start_backend)
            logger.debug(f"Showable.show: html is {'None' if html is None else f'{len(html)} chars'}, _notebook_rendering={'set' if self._notebook_rendering else 'unset'}, starts_with={repr(html[:80]) if html else None}")
            if html:
                logger.debug("Showable.show: calling display(HTML(...))")
                self._display_companion()
                display(HTML(html))
            return

        # Fall back to standard Bokeh show for non-notebook environments
        from bokeh.io import show as bokeh_show
        if start_backend:
            self._start_backend(deregister_after=True)
        bokeh_show(self)

    def _redisplay(self):
        """show(redisplay=True): BokehJS, the bridge and the GUI again, from the
        current state of the document (not the first rendering: the session has
        moved on since)."""
        from IPython.display import display, HTML
        from bokeh.io import output_notebook
        from bokeh.embed import components
        if is_colab():
            display(HTML('<div style="color: #a00">show(redisplay=True) is not available in Colab yet.</div>'))
            return
        mgr = getattr(self._app_context, 'comm_mgr', None) if self._app_context is not None else None
        state = getattr(getattr(mgr, 'state', None), 'name', '') if mgr is not None else ''
        if state in ('STOPPED', 'ERROR'):
            display(HTML('<div style="color: #a00">This session has ended; run the cell that created it again.</div>'))
            return
        # BokehJS and the cubevis libraries: the reloaded page has neither.
        output_notebook(hide_banner=True)
        # A new view of the bridge widget: a new comm for the new copy.
        transport = getattr(mgr, '_transport', None)
        if transport is not None and hasattr(transport, 'redisplay_bridge'):
            transport.redisplay_bridge()
        self._ensure_in_document()
        script, div = components(self)
        self._display_companion()
        display(HTML(f'{_wait_for_bokehjs(script, self.__class__)}\n{div}'))

    def __str__(self):
        """String conversion"""
        name = f", name='{self.name}'" if self.name else ""
        return f"{self.__class__.__name__}(id='{self.id}'{name} ...)"

    def __repr__(self):
        """String representation from repr(...)"""
        ui_type = type(self.ui).__name__ if self.ui else "None"
        doc_info = f"doc='{id(self.document)}'" if self.document else "doc=None"
        backend_info = f"backend='{'started' if getattr(self, '_backend_startup_count', 0) else 'not-started'}'"
        return f"{self.__class__.__name__}(id='{self.id}', name='{self.name}', ui='{ui_type}', {doc_info}, {backend_info})"


def _wait_for_bokehjs(script: str, cls=None) -> str:
    """Make a ``components()`` script wait until BokehJS and cubevisjs are loaded.

    ``components()`` assumes BokehJS is already on the page.  In a notebook that
    holds for a cell just run, but not for an output JupyterLab restores when the
    notebook is reopened or the page reloaded: the restored script runs before the
    restored loader has loaded BokehJS ("Bokeh is not defined"), and the visplot
    output stays empty (seen in JupyterLab 4.6, 2026-11-24).  The wrapped script
    polls for ``Bokeh.embed`` and for this model being registered (cubevisjs),
    then runs the original once; it gives up after 60 s with a console error.
    """
    import re
    m = re.search(r"<script[^>]*>(.*)</script>", script, flags=re.S)
    if not m:
        return script
    name = None
    if cls is not None:
        name = getattr(cls, "__qualified_model__", None) or f"{cls.__module__}.{cls.__name__}"
    name_js = "null" if name is None else repr(name)
    inner = m.group(1)
    return (
        '<script type="text/javascript">\n'
        "(function() {\n"
        f"  var model = {name_js};\n"
        "  function ready() {\n"
        "    var B = window.Bokeh;\n"
        "    if (!B || !B.embed) return false;\n"
        "    if (!model) return true;\n"
        "    try { return !!(B.Models && B.Models.get(model)); } catch (e) { return false; }\n"
        "  }\n"
        f"  function run() {{\n{inner}\n  }}\n"
        "  if (ready()) { run(); return; }\n"
        "  var waited = 0;\n"
        "  var timer = setInterval(function() {\n"
        "    if (ready()) { clearInterval(timer); run(); }\n"
        "    else if ((waited += 50) > 60000) {\n"
        "      clearInterval(timer);\n"
        "      console.error('cubevis: BokehJS or cubevisjs did not load; the output cannot be shown');\n"
        "    }\n"
        "  }, 50);\n"
        "})();\n"
        "</script>"
    )

