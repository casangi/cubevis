########################################################################
#
# Copyright (C) 2022,2023,2024,2025
# Associated Universities, Inc. Washington DC, USA.
#
# This script is free software; you can redistribute it and/or modify it
# under the terms of the GNU Library General Public License as published by
# the Free Software Foundation; either version 2 of the License, or (at your
# option) any later version.
#
# This library is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
# FITNESS FOR A PARTICULAR PURPOSE.  See the GNU Library General Public
# License for more details.
#
# You should have received a copy of the GNU Library General Public License
# along with this library; if not, write to the Free Software Foundation,
# Inc., 675 Massachusetts Ave, Cambridge, MA 02139, USA.
#
# Correspondence concerning AIPS++ should be adressed as follows:
#        Internet email: casa-feedback@nrao.edu.
#        Postal address: AIPS++ Project Office
#                        National Radio Astronomy Observatory
#                        520 Edgemont Road
#                        Charlottesville, VA 22903-2475 USA
#
########################################################################
'''implementation of the ``InteractiveCleanUI`` application for interactive control
of tclean'''

import os
import sys
import copy
import asyncio
import logging
import websockets
from os.path import basename, abspath, exists, join
import numpy as np
from uuid import uuid4
from html import escape as html_escape
from contextlib import asynccontextmanager
from bokeh.models import Button, TextInput, Checkbox, Div, LinearAxis, CustomJS, Spacer, Span, HoverTool, DataRange1d, Step, InlineStyleSheet
from bokeh.events import ModelEvent, MouseEnter
from bokeh.models import TabPanel, Tabs,  Range1d
from bokeh.plotting import ColumnDataSource, figure, show
from bokeh.layouts import column, row, layout
from bokeh.io import reset_output as reset_bokeh_output, output_notebook
from bokeh.models.dom import HTML

from bokeh.models.ui.tooltips import Tooltip
from cubevis.bokeh.models import TipButton, Tip, EvTextInput, BokehAppContext
from cubevis.bokeh.transport import CommMgr
from cubevis.bokeh import BokehInit
from cubevis.bokeh.state import _companion

from cubevis.utils import resource_manager, reset_resource_manager, is_interactive_jupyter, find_pkg, load_pkg
from cubevis.utils import MutualExclusionManager

from cubevis.toolbox import CubeMask
from cubevis.imaging import as_imaging_session
from cubevis.bokeh.utils import svg_icon
from cubevis.utils import DocEnum
from cubevis import exe

from ._widgets import SharedWidgets

USE_MULTIPLE_GCLEAN_HACK=False

logger = logging.getLogger(__name__)

# The companion output's page side (notebook_state_design.md, case B;
# 2026-12-06).  Asks the kernel on load: once it answers, the companion is
# hidden while this page lives (hideCompanion); if the kernel keeps one,
# a picture of the shown image tab (its figures: image, and the convergence,
# spectrum or histogram plot beside it) goes to it 1.5 s after the last
# exchange with the kernel (each comm's send and its answer).  A saved
# notebook opened without a kernel shows the last one, and the dead GUI under
# it is hidden (hideStaleGui).
_COMPANION_SCRIPT_JS = """
(function () {
const doc = ctrl_pipe.document;
if (!doc || doc.__cvIcleanCompanion) return;
doc.__cvIcleanCompanion = true;
""" + _companion.COMPANION_PAGE_JS + _companion.CAPTURE_PNG_JS + """
let on = false, timer = null;
function shownArea() {
    const t = image_tabs.tabs[image_tabs.active];
    return t ? t.child : null;
}
function sendPicture() {
    timer = null;
    if ((window.__cvBusyN || 0) > 0) { schedule(); return; }
    let png = null;
    try { png = capturePng([shownArea()]); }
    catch (e) { console.warn('[iclean] picture of the GUI failed:', e); return; }
    if (png) conv_pipe.send(companion_id, {png: png});
}
function schedule() {
    if (!on) return;
    clearTimeout(timer);
    timer = setTimeout(sendPicture, 1500);
}
for (const m of doc._all_models.values()) {
    if (!(m.type || '').endsWith('.Comm') || m.__cvIcleanWrapped) continue;
    const orig = m.send.bind(m);
    m.__cvIcleanWrapped = true;
    m.send = function (mid, msg, cb) {
        if (mid === companion_id) return orig(mid, msg, cb);
        if (!cb) { const r = orig(mid, msg); schedule(); return r; }
        return orig(mid, msg, function (resp) {
            try { return cb(resp); } finally { schedule(); }
        });
    };
}
image_tabs.properties.active.change.connect(schedule);
// Stop (2026-12-06): the last picture, taken as Stop is pressed -- its click
// starts the cube's shutdown, whose answer disables the GUI; the companion's
// page rules then show this picture in the GUI's place.  Called from Stop's
// own click callback (InteractiveCleanUI._build_bokeh).
stop_btn.__cvFinalPicture = function () {
    if (!on) return;
    clearTimeout(timer);
    timer = null;
    let png = null;
    try { png = capturePng([shownArea()]); }
    catch (e) { console.warn('[iclean] last picture of the GUI failed:', e); }
    if (png) conv_pipe.send(companion_id, {png: png});
};
conv_pipe.send(companion_id, {}, function (r) {
    if (!r || r.status !== 'ok') return;           // no kernel
    hideCompanion();
    on = !!r.companion;
    schedule();                                    // a first picture
});
})();
"""


class InteractiveCleanUI:
    '''InteractiveCleanUI(...) implements interactive clean using Bokeh
    '''

    exclusion_mgr = MutualExclusionManager(
        name="interactive clean",
        valid_modes={
            "tab":              "❌ Cannot use iclean task display:\n\n" \
                                "Reason: bokeh.plotting.show() or iclean show method has already been\n" \
                                "        used for display of this class. Mixing display methods within\n" \
                                "        a single notebook corrupts Bokeh display within the notebook\n",
            "cell-bokeh-show":  "❌ Cannot use bokeh.plotting.show() display method:\n\n" \
                                "Reason: iclean show or task method has already been used for display\n" \
                                "        of this class. Mixing display methods within a single notebook\n" \
                                "        corrupts Bokeh display within the notebook\n",
            "cell-custom-show": "❌ Cannot use iclean show method:\n\n" \
                                "Reason: bokeh.plotting.show() or task has already been used for display\n" \
                                "        of this class. Mixing display methods within a single notebook\n" \
                                "        corrupts Bokeh display within the notebook\n",
        }
    )

    def __stop( self, _=None ):
        if not self.__result_future.done():
            logger.debug("InteractiveCleanUI.__stop: setting clean result")
            self.__result_future.set_result(self.__retrieve_result( ))
        else:
            logger.debug("InteractiveCleanUI.__stop: result already set")
        pass

    def __reset( self ):
        if self.__pipes_initialized:
            self._pipe = { 'control': None }
            self._clean = { 'converge': { 'state': { } }, 'last-success': None }
            reset_bokeh_output( )
            reset_resource_manager( )

        ###
        ### reset asyncio result future
        ###
        self.__result_future = None

        ###
        ### used by data pipe (websocket) initialization function
        ###
        self.__pipes_initialized = False

        ###
        ### error or exception result
        ###
        self._error_result = None

        ###
        ### iclean results
        ###
        self.__result = None
        self.__result_from_gui = None
        self.__history = None                   ### the imager's history, kept at the end (_finish_session)

    def __init__( self, session, user_args, transport='auto', prefs=None ):
        '''``session`` is the imaging layer (``cubevis.imaging.ImagingSession``):
        the imager and the images of each field.  A gclean-like object is
        accepted too and wrapped in a ``LocalImagingSession``.  ``transport`` is
        the ``CommMgr`` transport: 'websocket' for a browser tab, 'auto' for a
        notebook cell (where the GUI is shown decides, not where Python runs).
        ``prefs``: the preferences to use, as visplot's ``prefs=`` -- None (the
        user file, then ``$CUBEVIS_PREFS``), a path, a dict or False (built-in
        defaults only); iclean's are the ``iclean`` group (2026-12-06).'''

        ###
        ### With Bokeh 3.2.2, the spectrum and convergence plots extend beyond the edge of the
        ### browser window (requiring scrolling) if a width is not specified. It could be that
        ### this should be computed from the width of the tabbed control area at the right of
        ### the image display.
        ###
        self._conv_spect_plot_width = 450

        ###
        ### The companion output (notebook_state_design.md, case B; 2026-12-06): in a
        ### notebook, a picture of the GUI shown just before it, kept up to date from the
        ### page, which a saved notebook shows where the GUI was.  Off until
        ### InteractiveCleanNotebook turns it on (enable_companion).
        ###
        ###
        ### Preferences (2026-12-06): visplot's file and layers (cubevis.toolbox.visplot.prefs),
        ### the "iclean" group -- the image colormap and channel vs mask statistics.  Read
        ### where the GUI is built (a remote kernel supplies none of its own).
        ###
        from cubevis.toolbox.visplot import prefs as _prefs
        self._prefs = _prefs.load_prefs( prefs, quiet=True )
        for problem in self._prefs.problems:
            logger.warning( f"iclean {problem}" )
        self._companion_subject = user_args.get( 'imagename' )       ### its caption: "iclean of <imagename>"
        self._companion_key = "iclean-" + uuid4( ).hex[:12]
        self._companion_on = False
        self._companion_png = None
        self._companion_saved = None

        ###
        ### whether or not the session is being run from a jupyter notebook or script
        ###
        #self._is_notebook = is_interactive_jupyter()

        ##
        ## the http port for serving GUI in webpage if not running in script
        ##
        self._http_port = None

        ###
        ### the asyncio future that is used to transmit the result from interactive clean
        ###
        self.__result_future = None
        self.__history = None

        ###
        ### This is used to tell whether the websockets have been initialized, but also to
        ### indicate if __call__ is being called multiple times to allow for resetting Bokeh
        ###
        self.__pipes_initialized = False

        ###
        ### State required to manage iteration control
        ###
        self._control = { 'iteration': { } }

        ###
        ### color specs
        ###
        self._converge_color = { 'residual': 'black',
                                 'flux':     'forestgreen' }

        ###
        ### widgets shared across image tabs (multifield imaging)
        ###
        self._cube_palette = None
        self._image_bitmask_controls = None

        ###
        ### String which indicates the changes applied to the mask to indicte when
        ### the mask has changed... however, THIS IS NO LONGER USED
        ### It could be removed, but it adds minor overhead and would be
        ### DIFFICULT to add back in the future
        ###
        self._last_mask_breadcrumbs = ''

        ###
        ### masks drawn without a mask cube (see masks( )); nothing appends to it today
        ###
        self._mask_history = [ ]

        ###
        ### Set up dictionary of javascript code snippets
        ###
        self._initialize_javascript( )

        self._pipe = { 'control': None }
        self._clean = { 'converge': { 'state': { } }, 'last-success': None }

        ###
        ### create clean interface -- final version will have only one gclean object
        ###
        self._init_values = { "deconvolver": user_args['deconvolver'],
                              "cycleniter": user_args['cycleniter'],            ### used by _setup( )
                              "threshold": user_args['threshold'],              ### used by _setup( )
                              "cyclefactor": user_args['cyclefactor'],          ### used by _setup( )
                              "gain": user_args['gain'],                        ### used by _setup( )
                              "nsigma": user_args['nsigma'],                    ### used by _setup( )
                              "convergence_state": { 'convergence': {},         ### shares state between
                                                     'cyclethreshold': {} } }   ### __init__( ) and _setup( )

        def error_handler( *args, **kwargs ):
            logger.debug( f"InteractiveCleanUI...error_handler: {args}, {kwargs}" )

        def shutdown_handler( reason, description ):
            logger.debug("InteractiveCleanUI...shutdown_handler: calling stop function")
            self.__stop( )
            BokehInit.clear_app_context(self._app_context)

        def connection_closed_handler( reason, description ):
            ###
            ### A connection ended but the session is still alive -- the laptop
            ### slept, the network blipped, or the tab was reloaded. Do NOT call
            ### self.__stop( ) here: it resolves __result_future, which exits
            ### the `async with websockets.serve( ... )` block in _task_server( )
            ### and closes the listening socket the frontend is about to
            ### reconnect to.
            ###
            logger.debug( f"InteractiveCleanUI...connection_closed_handler: "
                          f"connection lost ({description}); awaiting reconnection" )

        def reconnect_handler( generation ):
            logger.debug( f"InteractiveCleanUI...reconnect_handler: "
                          f"frontend reconnected (generation={generation})" )

        self._app_context = BokehAppContext( comm_mgr=CommMgr( on_shutdown=shutdown_handler,
                                                               on_error=error_handler,
                                                               transport_type=transport ),
                                             app_state={                              ### while the state dictionary itself
                                                         'name': 'interactive clean', ### is used, these particular element
                                                         'initialized': True          ### are not currently used for anything
                                                       }, title='Interactive Clean' )

        ## comm manager for opening communication channels
        self._comm_mgr = self._app_context.comm_mgr

        ## Connection lifecycle: these fire for transient disconnects and are
        ## distinct from on_shutdown, which ends the session for good.
        self._comm_mgr.set_connection_closed_callback( connection_closed_handler )
        self._comm_mgr.set_reconnect_callback( reconnect_handler )

        ## Requests that were in flight when a connection dropped are replayed
        ## once the frontend returns. All interactive clean p2j traffic is
        ## idempotent GUI state, so redelivery is safe. Set to False if that
        ## ever stops being true.
        self._comm_mgr.resend_inflight_on_reconnect = True

        ## Wait indefinitely for the frontend to come back. Set to a number of
        ## seconds to have the session shut itself down after an outage of that
        ## length -- useful if a closed browser tab should not leave the Python
        ## side running forever.
        self._comm_mgr.reconnect_timeout = None

        ###
        ### the imaging layer: the imager (gclean) and the images of each field
        ###
        self._clean['session'] = as_imaging_session( session )
        self._stop_descriptions = self._clean['session'].stop_descriptions( )

        self._clean['fields'] = { f['id']: f for f in self._clean['session'].fields( ) }
        self._clean['imid'] = [ name for name in self._clean['fields'].keys( ) ]
        self._clean_targets = { id: { } for id in  self._clean['imid'] }
        self._clean['gclean_rest'] = [ ]
        self._initial_clean_params = { }

        imagename = self._clean['imid'][0]

        # Create folder for the generated html webpage - needs its own folder to not name conflict (must be 'index.html')
        webpage_dirname = imagename + '_webpage'
        ### Directory is created when an HTTP server is running
        ### (MAX)
#       if not os.path.isdir(webpage_dirname):
#          os.makedirs(webpage_dirname)
        self._webpage_path = os.path.abspath(webpage_dirname)

        for imid, imdetails in self._clean_targets.items( ):
            self._clean['imid'].append(imid)

            ###
            ### Residual path...
            ###
            if 'path' not in imdetails: imdetails['path'] = { }
            imdetails['path']['residual'] = self._clean['fields'][imid]['residual']
            imdetails['path']['mask'] = self._clean['fields'][imid]['mask']

        ###
        ### There is one set of tclean controls for all images/outlier/etc. because
        ### in the final version gclean will handle the iterations for all fields...
        ###
        cwidth = 64
        cheight = 40
        self._control['iteration'] = { }
        self._control['iteration']['continue'] = TipButton( max_width=cwidth, max_height=cheight, name='continue',
                                                        icon=svg_icon(icon_name="iclean-continue", size=18),
                                                        tooltip=Tooltip( content=HTML( '''Stop after <b>one major cycle</b> or when any stopping criteria is met.''' ), position='left') )
        self._control['iteration']['finish'] = TipButton( max_width=cwidth, max_height=cheight, name='finish',
                                                      icon=svg_icon(icon_name="iclean-finish", size=18),
                                                      tooltip=Tooltip( content=HTML( '''<b>Continue</b> until some stopping criteria is met.''' ), position='left') )
        self._control['iteration']['stop'] = TipButton( button_type="danger", max_width=cwidth, max_height=cheight, name='stop',
                                                    icon=svg_icon(icon_name="iclean-stop", size=18),
                                                    tooltip=Tooltip( content=HTML( '''<p>Clicking a <font color="red">red</font> stop button will cause this tab to close and control will return to Python.<p>Clicking an <font color="orange">orange</font> stop button will cause <tt>tclean</tt> to stop after the current major cycle.''' ), position='left' ) )

        for idx, (imid, imdetails) in enumerate(self._clean_targets.items( )):
            imdetails['gui'] = { }

            imdetails['gui'] = { 'params': { 'iteration': { }, 'automask': { } },
                                 'image': { },
                                 'image-adjust': { } }

            ###
            ### Only the first image should initialize the initial convergence state
            ###
            imdetails['gui']['cube'] = CubeMask( self._clean['session'].cube( imid ), mask=imdetails['path']['mask'],
                                                 palette=self._prefs.get( 'iclean', 'palette' ),
                                                 statistics=self._prefs.get( 'iclean', 'statistics' ),
                                                 init_script=CustomJS( args=dict( initial_convergence_state=self._init_values["convergence_state"],
                                                                                  clean_ctrl=self._control['iteration'],
                                                                                  name=imid ),
                                                                       ### save appstate as _appstate in image source for future access
                                                                       code='''cb_obj.appstate.convergence_data = initial_convergence_state
                                                                               cb_obj.origin._appstate = cb_obj.appstate
                                                                               clean_ctrl.continue.disable_add_sub = cb_obj.origin.disable_add_sub.values
                                                                               clean_ctrl.finish.disable_add_sub = cb_obj.origin.disable_add_sub.values
                                                                               clean_ctrl.stop.disable_add_sub = cb_obj.origin.disable_add_sub.values
                                                                               cb_obj.origin.disable_add_sub.values.message = "cannot modify mask during cleaning"''' )
                                                             if idx == 0 else None )

            ###
            ### Auto Masking Parameters
            ###
            imdetails['params'] = { }
            imdetails['params']['am'] = { }
            imdetails['params']['am']['usemask'] = user_args['usemask']
            imdetails['params']['am']['noisethreshold'] = user_args['noisethreshold']
            imdetails['params']['am']['sidelobethreshold'] = user_args['sidelobethreshold']
            imdetails['params']['am']['lownoisethreshold'] = user_args['lownoisethreshold']
            imdetails['params']['am']['minbeamfrac'] = user_args['minbeamfrac']
            imdetails['params']['am']['negativethreshold'] = user_args['negativethreshold']
            imdetails['params']['am']['dogrowprune'] = user_args['dogrowprune']
            imdetails['params']['am']['fastnoise'] = user_args['fastnoise']

    def _init_pipes( self ):
        if not self.__pipes_initialized:
            self.__pipes_initialized = True
            self._pipe['control'] = self._comm_mgr.open( description="interactive clean control" )
            ###
            ### Progress of a running cycle, pushed to the browser (design step 4b): squashed,
            ### so a slow link holds at most the newest update rather than a backlog.
            ###
            self._pipe['progress'] = self._comm_mgr.open( description="cycle progress", squash_queue=True )
            self._progress_id = str(uuid4( ))
            ###
            ### One pipe for updating the convergence plots.
            ###
            self._clean['converge'] = { 'state': None }
            self._clean['converge']['pipe'] = self._comm_mgr.open( description="convergence update" )
            self._clean['converge']['id'] = str(uuid4( ))

            # Get port for serving HTTP server if running in script
            # self._http_port = find_ws_address("")[1]
        for imid, imdetails in self._clean_targets.items( ):
            imdetails['gui']['cube']._init_pipes( )

    def _create_convergence_gui( self, imdetails, orient='horizontal', sizing_mode='stretch_width', **kw ):
        stopdesc = self._stop_descriptions.__getitem__

        TOOLTIPS='''<div>
                        <div>
                            <span style="font-weight: bold;">@type</span>
                            <span>@values</span>
                        </div>
                        <div>
                            <span style="font-weight: bold; font-size: 10px">cycle threshold</span>
                            <span>@cyclethreshold</span>
                        </div>
                        <div>
                            <span style="font-weight: bold; font-size: 10px">stop</span>
                            <span>@stopDesc</span>
                        </div>
                    </div>'''

        hover = HoverTool( tooltips=TOOLTIPS )

        ###
        ### Data source that will be used for updating the convergence plot
        ###
        stokes = 0
        convergence = imdetails['converge']['chan'][0][stokes]
        imdetails['converge-data'] = { }
        imdetails['converge-data']['flux']     = ColumnDataSource( data=dict( values=convergence['modelFlux'], iterations=convergence['iterations'],
                                                                              cyclethreshold=convergence['cycleThresh'],
                                                                              stopDesc=list( map( stopdesc, convergence['stopCode'] ) ),
                                                                              type=['flux'] * len(convergence['iterations']) ) )
        imdetails['converge-data']['residual'] = ColumnDataSource( data=dict( values=convergence['peakRes'],   iterations=convergence['iterations'],
                                                                              cyclethreshold=convergence['cycleThresh'],
                                                                              stopDesc=list( map( stopdesc, convergence['stopCode'] ) ),
                                                                              type=['residual'] * len(convergence['iterations'])) )
        imdetails['converge-data']['cyclethreshold'] = ColumnDataSource( data=dict( values=convergence['cycleThresh'], iterations=convergence['iterations'] ) )

        # Calculate explicit ranges for each dataset
        flux_values = convergence['modelFlux']
        residual_values = convergence['peakRes']
        iterations = convergence['iterations']
        cyclethresh_values = convergence['cycleThresh']

        # Calculate ranges with padding
        if len(flux_values) > 0:
            flux_min, flux_max = np.min(flux_values), np.max(flux_values)
            flux_padding = max((flux_max - flux_min) * 0.1, abs(flux_max * 0.05)) if flux_max != flux_min else abs(flux_max * 0.1)
        else:
            flux_min, flux_max, flux_padding = 0, 1, 0.1

        if len(residual_values) > 0:
            residual_min, residual_max = np.min(residual_values), np.max(residual_values)
            residual_padding = max((residual_max - residual_min) * 0.1, abs(residual_max * 0.05)) if residual_max != residual_min else abs(residual_max * 0.1)
        else:
            residual_min, residual_max, residual_padding = 0, 1, 0.1

        # Create Range1d objects
        flux_range = Range1d(start=flux_min - flux_padding, end=flux_max + flux_padding)
        residual_range = Range1d(start=residual_min - residual_padding, end=residual_max + residual_padding)

        # Ensure ranges are valid (non-zero span)
        if flux_range.end - flux_range.start < 1e-10:
            center = flux_range.start
            if abs(center) < 1e-10:  # If center is essentially 0
                flux_range.start = -0.1
                flux_range.end = 1.0
            else:
                span = max(abs(center * 0.2), 0.1)
                flux_range.start = center - span
                flux_range.end = center + span

        if residual_range.end - residual_range.start < 1e-10:
            center = residual_range.start
            span = max(abs(center * 0.2), 0.1)
            residual_range.start = center - span
            residual_range.end = center + span

        # ORIENTATION CONFIGURATION - this eliminates the conditional branches
        config = {
            'vertical': {
                'iteration_axis': 'y',
                'data_axis': 'x',
                'main_axis_label': 'Iteration (cycle threshold dotted red)',
                'residual_axis_label': 'Peak Residual',
                'flux_axis_label': 'Total Flux',
                'residual_axis_pos': 'above',
                'flux_axis_pos': 'above',
                'extra_ranges_key': 'extra_x_ranges',
                'glyph_coords': ('values', 'iterations'),  # (x, y)
                'range_name_param': 'x_range_name'
            },
            'horizontal': {
                'iteration_axis': 'x',
                'data_axis': 'y',
                'main_axis_label': 'Iteration (cycle threshold dotted red)',
                'residual_axis_label': 'Peak Residual',
                'flux_axis_label': 'Total Flux',
                'residual_axis_pos': 'right',
                'flux_axis_pos': 'right',
                'extra_ranges_key': 'extra_y_ranges',
                'glyph_coords': ('iterations', 'values'),  # (x, y)
                'range_name_param': 'y_range_name'
            }
        }

        cfg = config[orient]

        # Create figure with no default axes; to control the axes they must
        # be explicitly set to None
        imdetails['gui']['convergence'] = figure( sizing_mode=sizing_mode,
                                                  x_axis_location=None, y_axis_location=None,
                                                  tools=[ hover ], toolbar_location=None, **kw )

        # Set up extra ranges
        setattr(imdetails['gui']['convergence'], cfg['extra_ranges_key'], {
            'residual_range': residual_range,
            'flux_range': flux_range
        })

        # Store references for JavaScript updates
        imdetails['converge-ranges'] = {
            'residual_range': residual_range,
            'flux_range': flux_range
        }

        # Create main iteration axis
        main_axis = LinearAxis(axis_label=cfg['main_axis_label'])
        main_axis_pos = 'below' if cfg['iteration_axis'] == 'x' else 'left'
        imdetails['gui']['convergence'].add_layout(main_axis, main_axis_pos)

        # Create glyphs using configuration
        x_coord, y_coord = cfg['glyph_coords']
        range_param = {cfg['range_name_param']: 'residual_range'}

        imdetails['gui']['convergence'].step( x_coord, y_coord, source=imdetails['converge-data']['cyclethreshold'],
                                              line_color='red', line_dash='dotted', line_width=2, **range_param )
        imdetails['gui']['convergence'].line( x_coord, y_coord, source=imdetails['converge-data']['residual'],
                                              line_color=self._converge_color['residual'], **range_param )
        imdetails['gui']['convergence'].scatter( x_coord, y_coord, source=imdetails['converge-data']['residual'],
                                                 color=self._converge_color['residual'], size=10, **range_param )

        # Flux glyphs
        range_param = {cfg['range_name_param']: 'flux_range'}
        imdetails['gui']['convergence'].line( x_coord, y_coord, source=imdetails['converge-data']['flux'],
                                              line_color=self._converge_color['flux'], **range_param )
        imdetails['gui']['convergence'].scatter( x_coord, y_coord, source=imdetails['converge-data']['flux'],
                                                 color=self._converge_color['flux'], size=10, **range_param )

        # Create and style residual axis
        residual_axis_param = {cfg['range_name_param'].replace('_name', '_name'): 'residual_range'}
        residual_axis = LinearAxis(axis_label=cfg['residual_axis_label'], **residual_axis_param)
        residual_axis.axis_line_color = self._converge_color['residual']
        residual_axis.major_label_text_color = self._converge_color['residual']
        residual_axis.axis_label_text_color = self._converge_color['residual']
        residual_axis.major_tick_line_color = self._converge_color['residual']
        residual_axis.minor_tick_line_color = self._converge_color['residual']
        imdetails['gui']['convergence'].add_layout(residual_axis, cfg['residual_axis_pos'])

        # Create and style flux axis
        flux_axis_param = {cfg['range_name_param'].replace('_name', '_name'): 'flux_range'}
        flux_axis = LinearAxis(axis_label=cfg['flux_axis_label'], **flux_axis_param)
        flux_axis.axis_line_color = self._converge_color['flux']
        flux_axis.major_label_text_color = self._converge_color['flux']
        flux_axis.axis_label_text_color = self._converge_color['flux']
        flux_axis.major_tick_line_color = self._converge_color['flux']
        flux_axis.minor_tick_line_color = self._converge_color['flux']
        imdetails['gui']['convergence'].add_layout(flux_axis, cfg['flux_axis_pos'])

        # Store axis references for JavaScript access
        imdetails['converge-axes'] = {
            'residual_axis': residual_axis,
            'flux_axis': flux_axis
        }

    def _build_bokeh( self ):
        '''create and show GUI
        '''
        ###
        ### Will contain the top level GUI
        ###
        self._fig = { }

        ###
        ### Python-side handler for events from the interactive clean control buttons
        ###
        async def clean_handler( msg, context, self=self ):
            if msg['action'] == 'next' or msg['action'] == 'finish':

                ###
                ### The browser's mask edits are already in the mask cube (CubeMask's 'mask-mod'
                ### handler writes them through the field's ImageCube), so only the iteration
                ### and automask settings go to the imager. (Until 2026-11 a branch here, for
                ### msg['value']['mask'], deleted '<imagename>.mask' and converted drawn regions;
                ### the browser never sends 'mask' -- it sends 'masks' -- so it never ran.)
                ###
                ### What a page that connects later is told (session_state( ), issue 1 of
                ### issue35_spinoffs.md): set here, cleared when the cycle has its result.
                ###
                self._clean['running'] = True
                try:
                    result = await run_cycle( msg )
                finally:
                    self._clean['running'] = False
                self._clean['last-result'] = result
                if result.get( 'cmd' ):
                    self._clean['log'].extend( result['cmd'] )
                return result

            elif msg['action'] == 'stop':
                logger.debug(f"InteractiveCleanUI...clean_handler received shutdown message")
                context.request_shutdown( "user requested stop" )
                return dict( result='stopped', update=dict( ) )
            elif msg['action'] == 'status':
                return dict( result="ok", update=dict( ) )
            else:
                print( "got something else: '%s'" % msg['action'] )

        async def run_cycle( msg, self=self ):
                convergence_state={ 'convergence': {}, 'cyclethreshold': {} }
                ###
                ### A failure -- the imager raising, a value it refuses, or with a remote session the
                ### worker or the kernel gone (design step 4, notes §68) -- is answered as an 'error'
                ### the browser shows, with the controls enabled again.  Until 2026-11-07 an exception
                ### here left the browser waiting for ever ("Running one set of deconvolution
                ### iterations"), and a value update() refused was ignored: the cycle ran with the
                ### previous values.
                ###
                try:
                    err,errmsg = self._clean['session'].update( dict( **msg['value']['iteration'],
                                                                     **msg['value']['automask'] ) )
                    if err != 0:
                        return self._cycle_error( errmsg or f'the imager refused the new values (code {err})' )
                    ### the imager has these now: a page connecting later shows them
                    self._clean['controls'] = { 'iteration': dict( msg['value']['iteration'] ),
                                                'automask': dict( msg['value']['automask'] ) }

                    iteration_limit = int(msg['value']['iteration']['niter'])
                    reporter = asyncio.ensure_future( self._report_progress(
                                   'Running multiple iterations' if msg['action'] == 'finish' else
                                   'Running one set of deconvolution iterations' ) )
                    try:
                        stopdesc, stopcode, majordone, majorleft, iterleft, self._convergence_data = await self._clean['session'].arun_cycle( )
                    finally:
                        reporter.cancel( )

                    clean_cmds = self._clean['session'].log( )
                except Exception as exc:
                    return self._cycle_error( exc )

                for key, value in self._convergence_data.items( ):

                    if len(value['chan']) == 0 or stopcode[0] == -1:
                        ### stopcode[0] == -1 indicates an error condition within gclean
                        return dict( result='error', stopcode=stopcode, cmd=clean_cmds,
                                     convergence=None, majordone=majordone,
                                     majorleft=majorleft, iterleft=iterleft, stopdesc=stopdesc )

                    convergence_state['convergence'][key] = value['chan']
                    convergence_state['cyclethreshold'][key] = value['major']['cyclethreshold']

                ### stopcode[0] != 0 indicates that some stopping criteria has been reached
                ###               this will also catch errors as well as convergence
                ###               (so 'converged' isn't quite right...)
                self._clean['last-success'] = dict( result='converged' if stopcode[0] else 'update', stopcode=stopcode, cmd=clean_cmds,
                                                   convergence=convergence_state['convergence'],
                                                   iterdone=iteration_limit - iterleft, iterleft=iterleft,
                                                   majordone=majordone, majorleft=majorleft, cyclethreshold=convergence_state['cyclethreshold'], stopdesc=stopdesc )
                ### what the iteration controls show after this result (the browser's refresh( ))
                self._clean['controls']['iteration']['niter'] = str( iterleft )
                self._clean['controls']['iteration']['nmajor'] = str( majorleft )
                return self._clean['last-success']

        def session_handler( msg, context=None ):
            '''A page connecting to this session -- a reload, a reopened notebook,
            ``show(redisplay=True)`` -- asks for its state (issue 1).'''
            state = self.session_state( )
            logger.debug( f"InteractiveCleanUI...session_handler: running={state['running']} "
                          f"cycled={state['controls'] is not None}" )
            return state

        ###
        ### set up websockets which will be used for control and convergence updates
        ###
        self._init_pipes( )

        ###
        ### Setup id that will be used for messages from each button
        ###
        self._clean_ids = { }
        for btn in "continue", 'finish', 'stop':
            self._clean_ids[btn] = str(uuid4( ))
            #print("%s: %s" % ( btn, self._clean_ids[btn] ) )
            self._pipe['control'].register( self._clean_ids[btn], clean_handler )
        ###
        ### The session's state for a page that connects (issue 1). On the control pipe a
        ### request waits behind a running cycle (the comm's lock), so its reply is the state
        ### after that cycle; on the convergence pipe it is answered at once (see the
        ### 'session-restore' script in _initialize_javascript).
        ###
        self._clean_ids['session'] = str(uuid4( ))
        self._pipe['control'].register( self._clean_ids['session'], session_handler )
        ###
        ### The companion (case B): on the convergence pipe, which a running cycle does not
        ### hold, so the page hides the companion at once and its pictures are not queued.
        ###
        self._clean_ids['companion'] = str(uuid4( ))
        self._clean['converge']['pipe'].register( self._clean_ids['companion'], self._handle_companion )
        ###
        ### "Save my defaults..." (preferences, 2026-12-06): on the convergence pipe too, so a
        ### save is not held behind a running cycle
        ###
        self._clean_ids['save_prefs'] = str(uuid4( ))
        self._clean['converge']['pipe'].register( self._clean_ids['save_prefs'], self._handle_save_prefs )

        ###
        ### The single SHARED help button will be supplied by the first CubeMask...
        ###
        help_button = None
        ###
        ### First status line will be reused...
        ###
        status_line = None

        ###
        ### Manage the widgets which are shared between tabs...
        ###
        icw = SharedWidgets( )
        toolbars = [ ]
        for imid, imdetails in self._clean_targets.items( ):
            imdetails['gui']['stats'] = imdetails['gui']['cube'].statistics( name=f"{imid} stats" )
            imdetails['image-channels'] = imdetails['gui']['cube'].shape( )[3]

            ### a fixed height, the clean buttons' beside it: a longer status (progress, an
            ### error) scrolls inside it rather than growing the top row, which shrank and
            ### moved the image as the text changed (notes §74)
            status_line = imdetails['gui']['stopcode'] = imdetails['gui']['cube'].status_text( "<p>initial residual image</p>" if imdetails['image-channels'] > 1 else "<p>initial <b>single-channel</b> residual image</p>", width=230, height=self.STATUS_HEIGHT, height_policy='fixed', styles={ 'overflow-y': 'auto' }, reuse=status_line )

            ###
            ### Retrieve convergence information
            ###
            def convergence_handler( msg, self=self, imid=imid, context=None ):
                if msg['action'] == 'retrieve':
                    return { 'result': self._clean['last-success'] }
                elif msg['action'] == 'session':
                    return self.session_state( )
                else:
                    return { 'result': None, 'error': 'unrecognized action' }

            self._clean['converge']['pipe'].register( self._clean['converge']['id'], convergence_handler )

            ###
            ### help page for cube interactions
            ###
            if help_button is None:
                help_button = imdetails['gui']['cube'].help( rows=[ '<tr><td><i><b>red</b> stop button</i></td><td>clicking the stop button (when red) will close the dialog and control to python</td></tr>',
                                                                    '<tr><td><i><b>orange</b> stop button</i></td><td>clicking the stop button (when orange) will return control to the GUI after the currently executing tclean run completes</td></tr>' ], position='right' )

            self._create_convergence_gui( imdetails, orient='horizontal', sizing_mode='stretch_height', width=self._conv_spect_plot_width )

            imdetails['gui']['params']['iteration']['nmajor'] = icw.nmajor( title='nmajor', value="%s" % self._initial_clean_params['nmajor'], width=90 )
            imdetails['gui']['params']['iteration']['niter'] = icw.niter( title='niter', value="%s" % self._initial_clean_params['niter'], width=90 )
            imdetails['gui']['params']['iteration']['cycleniter'] = icw.cycleniter( title="cycleniter", value="%s" % self._initial_clean_params['cycleniter'], width=90 )
            imdetails['gui']['params']['iteration']['threshold'] = icw.threshold( title="threshold", value="%s" % self._initial_clean_params['threshold'], width=90 )
            imdetails['gui']['params']['iteration']['cyclefactor'] = icw.cyclefactor( value="%s" % self._initial_clean_params['cyclefactor'], title="cyclefactor", width=90 )
            imdetails['gui']['params']['iteration']['gain'] = icw.gain( title='gain', value="%s" % self._initial_clean_params['gain'], width=90 )
            imdetails['gui']['params']['iteration']['nsigma'] = icw.nsigma( title='nsigma', value="%s" % self._initial_clean_params['nsigma'], width=90 )

            if imdetails['params']['am']['usemask'] == 'auto-multithresh':
                ###
                ### Currently automasking tab is only available when the user selects 'auto-multithresh'
                ###
                imdetails['gui']['params']['automask']['active'] = True
                imdetails['gui']['params']['automask']['noisethreshold'] = icw.noisethreshold( title='noisethreshold', value="%s" % imdetails['params']['am']['noisethreshold'], margin=( 5, 25, 5, 5 ), width=90 )
                imdetails['gui']['params']['automask']['sidelobethreshold'] = icw.sidelobethreshold( title='sidelobethreshold', value="%s" % imdetails['params']['am']['sidelobethreshold'], margin=( 5, 25, 5, 5 ), width=90 )
                imdetails['gui']['params']['automask']['lownoisethreshold'] = icw.lownoisethreshold( title='lownoisethreshold', value="%s" % imdetails['params']['am']['lownoisethreshold'], margin=( 5, 25, 5, 5 ), width=90 )
                imdetails['gui']['params']['automask']['minbeamfrac'] = icw.minbeamfrac( title='minbeamfrac', value="%s" % imdetails['params']['am']['minbeamfrac'], width=90 )
                imdetails['gui']['params']['automask']['negativethreshold'] = icw.negativethreshold( title='negativethreshold', value="%s" % imdetails['params']['am']['negativethreshold'], margin=( 5, 25, 5, 5 ), width=90 )
                imdetails['gui']['params']['automask']['dogrowprune'] = icw.dogrowprune( label='dogrowprune', active=imdetails['params']['am']['dogrowprune'], margin=( 15, 25, 5, 5 ) )
                imdetails['gui']['params']['automask']['fastnoise'] = icw.fastnoise( label='fastnoise', active=imdetails['params']['am']['fastnoise'], margin=( 15, 25, 5, 5 ) )


            imdetails['gui']['image']['src'] = imdetails['gui']['cube'].js_obj( )
            imdetails['gui']['image']['fig'] = imdetails['gui']['cube'].image( grid=False, height_policy='max', width_policy='max',
                                                                               channelcb=CustomJS( args=dict( img_state={ 'src': imdetails['gui']['image']['src'],
                                                                                                                          'flux': { 'source': imdetails['converge-data']['flux'],
                                                                                                                                    'axis': imdetails['converge-axes']['flux_axis'],
                                                                                                                                    'range': imdetails['converge-ranges']['flux_range'] },
                                                                                                                          'residual': { 'source': imdetails['converge-data']['residual'],
                                                                                                                                        'axis': imdetails['converge-axes']['residual_axis'],
                                                                                                                                        'range': imdetails['converge-ranges']['residual_range'] },
                                                                                                                          'cyclethreshold': imdetails['converge-data']['cyclethreshold'] },
                                                                                                              imid=imid,
                                                                                                              ctrl={ 'converge': self._clean['converge'] },
                                                                                                              stopdescmap=self._stop_descriptions ),
                                                                                                   code=self._js['update-converge'] +
                                                                                                        '''update_convergence_single( img_state, cb_obj._appstate.convergence_data.convergence[imid] )''' ) )

            ###
            ### collect toolbars for syncing selection
            ###
            toolbars.append(imdetails['gui']['image']['fig'].toolbar)

            ###
            ### spectrum plot must be disabled during iteration due to "tap to change channel" functionality
            ###
            if imdetails['image-channels'] > 1:
                imdetails['gui']['spectrum'] = imdetails['gui']['cube'].spectrum( orient='vertical', sizing_mode='stretch_height', width=self._conv_spect_plot_width )
                imdetails['gui']['slider'] = imdetails['gui']['cube'].slider( show_value=False, title='', margin=(14,5,5,5), sizing_mode="scale_width" )
                imdetails['gui']['goto'] = imdetails['gui']['cube'].goto( )
            else:
                imdetails['gui']['spectrum'] = None
                imdetails['gui']['slider'] = None
                imdetails['gui']['goto'] = None

            imdetails['gui']['channel-ctrl'] = imdetails['gui']['cube'].channel_ctrl( )

            imdetails['gui']['cursor-pixel-text'] = imdetails['gui']['cube'].pixel_tracking_text( margin=(-3, 5, 3, 30) )

            self._image_bitmask_controls = imdetails['gui']['cube'].bitmask_ctrl( reuse=self._image_bitmask_controls, button_type='light' )

            if imdetails['params']['am']['usemask'] == 'auto-multithresh':
                imdetails['gui']['auto-masking-panel'] = [ TabPanel( child=column( row( Tip( imdetails['gui']['params']['automask']['noisethreshold'],
                                                                                             tooltip=Tooltip( content=HTML( 'sets the signal-to-noise threshold above which significant emission is masked during the initial round of mask creation' ),
                                                                                                              position='bottom' ) ),
                                                                                        Tip( imdetails['gui']['params']['automask']['sidelobethreshold'],
                                                                                             tooltip=Tooltip( content=HTML( 'sets a threshold based on the sidelobe level above which significant emission is masked during the initial round of mask creation' ),
                                                                                                              position='bottom' ) ),
                                                                                        Tip( imdetails['gui']['params']['automask']['minbeamfrac'],
                                                                                             tooltip=Tooltip( content=HTML( 'sets the minimum size a region must be to be retained in the mask' ),
                                                                                                              position='bottom' ) ) ),
                                                                                   row( Tip( imdetails['gui']['params']['automask']['lownoisethreshold'],
                                                                                             tooltip=Tooltip( content=HTML( 'sets the threshold into which the initial mask (which is determined by either noisethreshold or sidelobethreshold) is expanded in order to include low signal-to-noise regions in the mask' ),
                                                                                                              position='bottom' ) ),
                                                                                        Tip( imdetails['gui']['params']['automask']['negativethreshold'],
                                                                                             tooltip=Tooltip( content=HTML( 'sets the signal-to-noise threshold for absorption features to be masked' ),
                                                                                                              position='bottom' ) ) ),
                                                                                   row( Tip( imdetails['gui']['params']['automask']['dogrowprune'],
                                                                                             tooltip=Tooltip( content=HTML( 'allows you to turn off the pruning of the low signal-to-noise mask, which speeds up masking for images and cubes with complex low signal-to-noise emission' ),
                                                                                                              position='bottom' ) ),
                                                                                        Tip( imdetails['gui']['params']['automask']['fastnoise'],
                                                                                             tooltip=Tooltip( content=HTML( 'When set to True, a simpler but faster noise calucation is used' ),
                                                                                                              position='bottom' ) ) ) ),
                                                                                   title='Automask' ) ]
            else:
                imdetails['gui']['auto-masking-panel'] = [ ]


        ###
        ### synchronize toolbar selections among figures
        ###
        if toolbars:
            for tb in toolbars:
                tb.js_on_change( 'active_changed',
                                 ###
                                 ### toolbars must filter out 'tb' to avoid circular references
                                 ###
                                 CustomJS( args=dict(toolbars=[t for t in toolbars if t.id != tb.id]),
                                           code='''casalib.map( (gest,tool) => {
                                                                    if ( tool.active ) {
                                                                        // a tool which belongs to the toolbar that signaled a change
                                                                        // is active for this gesture...
                                                                        toolbars.forEach( (other_tb) => {
                                                                            let new_active = other_tb.gestures[gest].tools.find(
                                                                                                 (t) => t.name == tool.active.name )
                                                                            if ( ! other_tb.gestures[gest].active ) {
                                                                                if ( new_active ) {
                                                                                    other_tb.gestures[gest].active = new_active
                                                                                    new_active.active = true
                                                                                }
                                                                            } else if ( other_tb.gestures[gest].active.name != tool.active.name ) {
                                                                                if ( new_active ) {
                                                                                    other_tb.gestures[gest].active.active = false
                                                                                    new_active.active = true
                                                                                    other_tb.gestures[gest].active = new_active
                                                                                }
                                                                            }
                                                                        } )
                                                                    } else {
                                                                        // a tool which belongs to the toolbar that signaled a change
                                                                        // is NOT active for this gesture...
                                                                        toolbars.forEach( (other_tb) => {
                                                                            if ( other_tb.gestures[gest] && other_tb.gestures[gest].active ) {
                                                                                other_tb.gestures[gest].active.active = false
                                                                                other_tb.gestures[gest].active = null
                                                                            }
                                                                        } )
                                                                    }
                                                                }, cb_obj.gestures )''' ) )

        ###
        ### button to display the tclean log -- in the final implmentation, outliers and other multifield imaging should be handled by gclean
        ###
        self._log_button = TipButton( max_width=help_button.width, max_height=help_button.height, name='log',
                                      icon=svg_icon(icon_name="bp-application-sm", size=25),
                                      tooltip=Tooltip( content=HTML('''click here to see the <pre>tclean</pre> execution log'''), position="right" ),
                                      margin=(-1, 0, -10, 0), button_type='light',
                                      stylesheets=[ InlineStyleSheet( css='''.bk-btn { border: 0px solid #ccc;  padding: 0 var(--padding-vertical) var(--padding-horizontal); margin-top: 3px; }''' ) ] )


        cb_args = dict( images_state={ k: { 'status': v['gui']['stopcode'],
                                                                                    'automask': v['gui']['params']['automask'],
                                                                                    'iteration': v['gui']['params']['iteration'],
                                                                                    'img': v['gui']['image']['fig'],
                                                                                    'src': v['gui']['cube'].js_obj( ),
                                                                                    'spectrum': v['gui']['spectrum'],
                                                                                    'src': v['gui']['image']['src'],
                                                                                    'flux': { 'source': v['converge-data']['flux'],
                                                                                              'axis': v['converge-axes']['flux_axis'],
                                                                                              'range': v['converge-ranges']['flux_range'] },
                                                                                    'cyclethreshold': v['converge-data']['cyclethreshold'],
                                                                                    'residual': { 'source': v['converge-data']['residual'],
                                                                                                  'axis': v['converge-axes']['residual_axis'],
                                                                                                  'range': v['converge-ranges']['residual_range'] },
                                                                                    'navi': { 'slider': v['gui']['slider'],
                                                                                              'goto': v['gui']['goto'],
                                                                                              ## it doesn't seem like pixel tracking must be disabled
                                                                                              ##'tracking': v['gui']['cursor-pixel-text'],
                                                                                              'stokes': v['gui']['channel-ctrl'][1] } }
                                                                               for k,v in self._clean_targets.items( ) },
                                                                ctrl={ 'converge': self._clean['converge'] },
                                                                clean_ctrl=self._control['iteration'],
                                                                state=dict( mode='interactive', stopped=False, awaiting_stop=False, mask="",
                                                                            cycle_running=False, progress_registered=False ),
                                                                ctrl_pipe=self._pipe['control'],
                                                                progress_pipe=self._pipe['progress'],
                                                                progress_id=self._progress_id,
                                                                ids=self._clean_ids,
                                                                logbutton=self._log_button,
                                                                stopdescmap=self._stop_descriptions
                                                              )
        self._control['iteration']['cb'] = CustomJS( args=cb_args,
                                                 code="const appstate = Bokeh.find.appState(cb_obj.origin);" +
                                                      self._js['update-converge'] + self._js['clean-refresh'] + self._js['clean-disable'] +
                                                      self._js['clean-enable'] + self._js['clean-status-update'] +
                                                      self._js['iter-gui-update'] + self._js['clean-wait'] + self._js['clean-progress'] +
                                                      '''function invalid_niter( s ) {
                                                             let v = parseInt( s )
                                                             if ( v > 0 ) return ''
                                                             if ( v == 0 ) return 'niter is zero'
                                                             if ( v < 0 ) return 'niter cannot be negative'
                                                             if ( isNaN(v) ) return 'niter must be an integer'
                                                         }
                                                         const itobj = Object.entries(images_state)[0][1].iteration
                                                         if ( ! state.stopped && cb_obj.origin.name == 'finish' ) {
                                                             let invalid = invalid_niter(itobj.niter.value)
                                                             if ( invalid ) update_status( invalid )
                                                             else {
                                                                 state.mode = 'continuous'
                                                                 update_status( 'Running multiple iterations' )
                                                                 disable( false )
                                                                 clean_ctrl.stop.button_type = "warning"
                                                                 const thevalue = get_update_dictionary( )
                                                                 progress_watch( )
                                                                 ctrl_pipe.send( ids[cb_obj.origin.name],
                                                                                 { action: 'finish',
                                                                                   value: thevalue },
                                                                                 update_gui )
                                                             }
                                                         }
                                                         if ( ! state.stopped && state.mode === 'interactive' &&
                                                              cb_obj.origin.name === 'continue' ) {
                                                             let invalid = invalid_niter(itobj.niter.value)
                                                             if ( invalid ) update_status( invalid )
                                                             else {
                                                                 update_status( 'Running one set of deconvolution iterations' )
                                                                 disable( true )
                                                                 // only send message for button that was pressed
                                                                 // it's unclear whether 'this.origin.' or 'cb_obj.origin.' should be used
                                                                 // (or even if 'XXX.origin.' is public)...
                                                                 progress_watch( )
                                                                 ctrl_pipe.send( ids[cb_obj.origin.name],
                                                                                 { action: 'next',
                                                                                   value: get_update_dictionary( ) },
                                                                                 update_gui )
                                                             }
                                                         }
                                                         if ( state.mode === 'interactive' && cb_obj.origin.name === 'stop' ) {
                                                             if ( confirm( "Are you sure you want to end this interactive clean session and close the GUI?" ) ) {
                                                                 disable( true )
                                                                 console.log('interactive clean: before shutdown')
                                                                 appstate.cube_done(
                                                                     Object.entries(images_state).reduce(
                                                                         (acc,[k,v]) => ({ ...acc, [k]: v.src.masks( ) }),
                                                                         { }
                                                                     ),
                                                                     (msg) => {
                                                                         console.log('interactive clean: after cube done')
                                                                         ctrl_pipe.send(
                                                                             ids[cb_obj.origin.name],
                                                                             { action: 'stop',
                                                                               value: { } },
                                                                             ( msg ) => {
                                                                                     console.log('interactive clean: after shutdown')
                                                                                     appstate.window_closed = true
                                                                             }
                                                                         )
                                                                         // RETURNING true indicates that
                                                                         // the window should be closed.
                                                                         return true
                                                                     }
                                                                 )
                                                             }
                                                         } else if ( state.mode === 'continuous' &&
                                                                     cb_obj.origin.name === 'stop' &&
                                                                     ! state.awaiting_stop ) {
                                                             disable( true )
                                                             state.awaiting_stop = true
                                                             ctrl_pipe.send( ids[cb_obj.origin.name],
                                                                             { action: 'status',
                                                                               value: { } },
                                                                             wait_for_tclean_stop )
                                                         }''' )


        self._control['iteration']['continue'].js_on_click( self._control['iteration']['cb'] )
        self._control['iteration']['finish'].js_on_click( self._control['iteration']['cb'] )
        self._control['iteration']['stop'].js_on_click( self._control['iteration']['cb'] )

        self._log_button.js_on_click( CustomJS( args=dict( logbutton=self._log_button ),
                                                code='''function format_log( elem ) {
                                                             return `<html>
                                                                     <head>
                                                                         <style type="text/css">
                                                                             body {
                                                                                 counter-reset: section;
                                                                             }
                                                                             p:not([no-num]):before {
                                                                                 font-weight: bold;
                                                                                 counter-increment: section;
                                                                                 content: "" counter(section) ": ";
                                                                             }
                                                                         </style>
                                                                     </head>
                                                                     <body>
                                                                         <h1>Interactive Clean History</h1>
                                                                     ` + elem.map((x) => x.startsWith('#') ? `<p no-num>${x}</p>` : `<p>${x}</p>`).join('\\n') + '</body>\\n</html>'
                                                         }
                                                         let b = cb_obj.origin
                                                         if ( ! b._window || b._window.closed ) {
                                                             b._window = window.open("about:blank","Interactive Clean Log")
                                                             b._window.document.write(format_log(b._log))
                                                             b._window.document.title = "Interactive Clean Log"
                                                             b._window.document.close( )
                                                         }''' ) )

        ###
        ### Setup script that will be called when the user closes the
        ### browser tab that is running interactive clean
        ###
        initial_log = self._clean['session'].log( )

        self._pipe['control'].add_init_script( args=dict( ctrl_pipe=self._pipe['control'],
                                                          ids=self._clean_ids,
                                                          logbutton=self._log_button,
                                                          log=initial_log,
                                                          initial_image=list(self._clean_targets.items( ))[0][0],
                                                          # a browser tab (websocket), not a notebook
                                                          stop_on_unload=self._comm_mgr.transport_type == 'websocket'
                                                         ),
                                               code=self._js['initialize'] +
                                                    '''if ( ! logbutton._log ) {
                                                           /*** store log list with log button for access in other callbacks ***/
                                                           logbutton._log = log
                                                       }''',
                                               description="interactive clean control pipe" )

        ###
        ### Bring the controls up to date with the session (issue 1): after the script above,
        ### so a page that loads (a reload, a reopened notebook, show(redisplay=True)) shows
        ### what the kernel has rather than the GUI as it was at show().
        ###
        self._pipe['control'].add_init_script( args=cb_args,
                                               code="const appstate = Bokeh.find.appState(logbutton);" +
                                                    self._js['update-converge'] + self._js['clean-refresh'] +
                                                    self._js['clean-disable'] + self._js['clean-enable'] +
                                                    self._js['clean-status-update'] + self._js['clean-progress'] +
                                                    self._js['session-restore'],
                                               description="interactive clean session restore" )

        tab_panels = list( map( self._create_image_panel, self._clean_targets.items( ) ) )

        for imid, imdetails in self._clean_targets.items( ):
            imdetails['gui']['cube'].connect( )

        image_tabs = Tabs( tabs=tab_panels, tabs_location='below', height_policy='max', width_policy='max' )

        ###
        ### The companion's page side (case B): hide it while this page talks to the kernel;
        ### a moment after each exchange, send a picture of the shown image tab.
        ###
        self._pipe['control'].add_init_script( args=dict( conv_pipe=self._clean['converge']['pipe'],
                                                          ctrl_pipe=self._pipe['control'],
                                                          companion_id=self._clean_ids['companion'],
                                                          image_tabs=image_tabs,
                                                          stop_btn=self._control['iteration']['stop'],
                                                          snap_key=self._companion_key ),
                                               code=_COMPANION_SCRIPT_JS,
                                               description="interactive clean companion" )
        ### Stop: the companion's last picture, in the same click as the shutdown it starts
        self._control['iteration']['stop'].js_on_click( CustomJS( code='''const f = cb_obj.origin.__cvFinalPicture
                                                                         if ( f ) f( )''' ) )

        self._app_context.ui = column( row( help_button,
                                            self._log_button,
                                            Spacer( height=self._control['iteration']['stop'].height, sizing_mode="scale_width" ),
                                            Div( text="<div><b>status:</b></div>" ),
                                            status_line,
                                            self._control['iteration']['stop'], self._control['iteration']['continue'],
                                            self._control['iteration']['finish'], sizing_mode="scale_width" ),
                                       row( image_tabs, height_policy='max', width_policy='max' ),
                                       height_policy='max', width_policy='max' )

        self._fig['layout'] = self._app_context

        ###
        ### Keep track of which image is currently active in appstate.image_name (which is
        ### initialized in self._js['initialize']). Also, update the current control sub-tab
        ### when the field main-tab is changed. An attempt to manage this all within the
        ### control sub-tabs using a reference to self._image_control_tab_groups from
        ### each control sub-tab failed with:
        ###
        ###     bokeh.core.serialization.SerializationError: circular reference
        ###
        ### This set of tabs is the primary, outer tabs where each tab contains the complete
        ### set of image controls
        ###
        image_tabs.js_on_change( 'active', CustomJS( args=dict( names=[ t[0] for t in self._clean_targets.items( ) ],
                                                                itergroups=self._image_control_tab_groups ),
                                                     code='''const appstate = Bokeh.find.appState(cb_obj)
                                                             if ( ! hasprop(appstate,'last_control_tab') ) {
                                                                 appstate.last_control_tab = 0
                                                             }
                                                             appstate.image_name = names[cb_obj.active]
                                                             itergroups[appstate.image_name].active = appstate.last_control_tab''' ) )

        # Change display type depending on runtime environment
        #if self._is_notebook:
        #    output_notebook()
        #else:
        #    ### Directory is created when an HTTP server is running
        #    ### (MAX)
###     #    output_file(self._imagename+'_webpage/index.html')
        #    pass

        return self._fig['layout']

    def _create_colormap_adjust( self, imdetails ):
        palette = imdetails['gui']['cube'].palette( reuse=self._cube_palette )
        return column( row( Div(text="<div><b>Colormap:</b></div>",margin=(5,2,5,25)), palette ),
                       imdetails['gui']['cube'].colormap_adjust( ),
                       self._save_prefs_widget( imdetails ), sizing_mode='stretch_both' )

    def _save_prefs_widget( self, imdetails ):
        '''The field's "Save my defaults..." -- one set of widgets, shown at the foot of
        both the Colormap and the Statistics tab (2026-12-06, Darrell): the same models in
        two places, so it opens, and reports, alike in both.'''
        if 'save-prefs' not in imdetails['gui']:
            imdetails['gui']['save-prefs'] = self._create_save_prefs( imdetails )
        return imdetails['gui']['save-prefs']

    def _create_save_prefs( self, imdetails ):
        '''"Save my defaults..." (preferences, 2026-12-06): the colormap and the statistics
        mode this field shows become the defaults -- in the file in use, or the one typed in
        *Save to* -- as visplot's button does; only what differs from the layer below is
        written.'''
        cube = imdetails['gui']['cube']
        stats = cube._statistics_mask                 ### None without a mask: not saved
        result = Div( text="", styles={ 'font-size': '11px', 'white-space': 'normal' }, margin=(2,5,2,25) )
        ### fixed widths: a stretched field pushed Save past the tab's right edge
        path_input = TextInput( title="Save to", value=str( self._prefs.save_path or self._prefs.user_path ),
                                width=290, margin=(0,5,0,25) )
        go = Button( label="Save", button_type="success", width=60, align='end' )
        save_row = row( path_input, go, visible=False )
        open_btn = Button( label="Save my defaults\u2026", button_type="light", width=150, margin=(5,5,2,25) )
        open_btn.js_on_click( CustomJS( args=dict( save_row=save_row, result=result ),
                                        code="save_row.visible = !save_row.visible; result.text = ''" ) )
        go.js_on_click( CustomJS( args=dict( conv_pipe=self._clean['converge']['pipe'],
                                             save_id=self._clean_ids['save_prefs'],
                                             palette=cube._palette, stats=stats,
                                             path_input=path_input, result=result ),
                                  code='''const msg = { palette: palette ? palette.label : null,
                                                        path: path_input.value }
                                          if ( stats ) msg.statistics = stats.label === 'Mask Statistics' ? 'mask' : 'channel'
                                          result.text = 'Saving\u2026'
                                          conv_pipe.send( save_id, msg, ( r ) => {
                                              const ok = r && r.status === 'ok'
                                              result.text = ( ok ? '\u2713 ' : '\u26a0 ' ) + ( ( r && r.message ) || 'no answer' )
                                              if ( ok && r.path ) path_input.value = r.path
                                          } )''' ) )
        return column( open_btn, save_row, result, sizing_mode='stretch_width' )


    def _create_control_image_tab( self, imid, imdetails ):
        result = Tabs( tabs=[ TabPanel(child=column( row( Tip( imdetails['gui']['params']['iteration']['nmajor'],
                                                             tooltip=Tooltip( content=HTML( 'maximum number of major cycles to run before stopping'),
                                                                              position='bottom' ) ),
                                                        Tip( imdetails['gui']['params']['iteration']['niter'],
                                                             tooltip=Tooltip( content=HTML( 'number of clean iterations to run' ),
                                                                              position='bottom' ) ),
                                                        Tip( imdetails['gui']['params']['iteration']['threshold'],
                                                             tooltip=Tooltip( content=HTML( 'stopping threshold' ),
                                                                              position='bottom' ) ) ),
                                                   row( Tip( imdetails['gui']['params']['iteration']['nsigma'],
                                                             tooltip=Tooltip( content=HTML( 'multiplicative factor for rms-based threshold stopping'),
                                                                              position='bottom' ) ),
                                                        Tip( imdetails['gui']['params']['iteration']['gain'],
                                                             tooltip=Tooltip( content=HTML( 'fraction of the source flux to subtract out of the residual image'),
                                                                              position='bottom' ) ) ),
                                                   row( Tip( imdetails['gui']['params']['iteration']['cycleniter'],
                                                             tooltip=Tooltip( content=HTML( 'maximum number of <b>minor-cycle</b> iterations' ),
                                                                              position='bottom' ) ),
                                                        Tip( imdetails['gui']['params']['iteration']['cyclefactor'],
                                                             tooltip=Tooltip( content=HTML( 'scaling on PSF sidelobe level to compute the minor-cycle stopping threshold' ),
                                                                              position='bottom_left' ) ), background="lightgray" ),
                                                   imdetails['gui']['convergence'], sizing_mode='stretch_height' ),
                                     title='Iteration' ) ] +
                          ( [ TabPanel( child=imdetails['gui']['spectrum'],
                                        title='Spectrum' ) ] if imdetails['image-channels'] > 1 else [ ] ) +
                          [ TabPanel( child=self._create_colormap_adjust(imdetails),
                                      title='Colormap' ),
                            TabPanel( child=column( *imdetails['gui']['stats'], self._save_prefs_widget( imdetails ) ),
                                      title='Statistics' ) ] + imdetails['gui']['auto-masking-panel'],
                     sizing_mode='stretch_height', tabs_location='below' )

        if not hasattr(self,'_image_control_tab_groups'):
            self._image_control_tab_groups = { }

        self._image_control_tab_groups[imid] = result

        ### This set of tabs is the secondary, inner tabs for different controls for an individual image
        result.js_on_change( 'active', CustomJS( args=dict( ),
                                                 code='''const appstate = Bokeh.find.appState(cb_obj)
                                                         appstate.last_control_tab = cb_obj.active''' ) )
        return result

    def _create_image_panel( self, imagetuple ):
        imid, imdetails = imagetuple



        return TabPanel( child=column( row( *imdetails['gui']['channel-ctrl'], imdetails['gui']['cube'].coord_ctrl( ),
                                            *self._image_bitmask_controls,
                                            #Spacer( height=5, height_policy="fixed", sizing_mode="scale_width" ),
                                            imdetails['gui']['cursor-pixel-text'],
                                            row( Spacer( sizing_mode='stretch_width' ),
                                                 imdetails['gui']['cube'].tapedeck( size='20px' ) if imdetails['image-channels'] > 1 else Div( ),
                                                 Spacer( height=5, width=350 ), width_policy='max' ),
                                            width_policy='max' ),
                                       row( imdetails['gui']['image']['fig'],
                                            column( row( imdetails['gui']['goto'],
                                                         imdetails['gui']['slider'],
                                                         width_policy='max' ) if imdetails['image-channels'] > 1 else Div( ),
                                                    self._create_control_image_tab(imid, imdetails), height_policy='max' ),
                                            height_policy='max', width_policy='max' ),
                                       height_policy='max', width_policy='max' ), title=imid )

    def __call__( self, exec_context, task_id=None ):
        '''Display GUI and process events until the user stops the application.

        Example:
            Create ``iclean`` object and display::

                print( "Result: %s" %
                       iclean( vis='refim_point_withline.ms', imagename='test', imsize=512,
                               cell='12.0arcsec', specmode='cube',
                               interpolation='nearest', ... )( ) )
        '''

        self._setup()

        # (Until 2026-11 an "if self._is_remote:" block printed ssh port forwarding
        # commands here; it was never enabled.  Remote interactive clean goes through
        # the imaging layer, cubevis.imaging, instead.)

        ###
        ### cubevis.exe subpkg supports adding a stop condition to allow for interrupt,
        ### but it is not needed for synchronous execution, e.g.
        ### self._exec['stop-condition'], self._exec['id'] = exec_context.create_stop_condition(task_id)
        ###
        self._exec = { 'stop-condition': None }

        return self._build_bokeh( ), exe.Task( self._task_server )

    async def _task_server( self ):
        self.__result_future = asyncio.Future( )

        if self._comm_mgr.address:
            ###
            ### The serve( ) context manager must outlive any individual
            ### connection: process_messages( ) is the per-connection handler,
            ### and it returns every time a socket drops. Keeping the listener
            ### open across those returns is what makes reconnection possible.
            ###
            ### The keepalive parameters make the server notice a dead peer in
            ### ~30s instead of waiting out TCP timeouts. The frontend runs its
            ### own application-level heartbeat, because browsers cannot send
            ### WebSocket ping frames from JavaScript.
            ###
            async with websockets.serve( self._comm_mgr.process_messages,
                                         self._comm_mgr.address[0],
                                         self._comm_mgr.address[1],
                                         ping_interval=20,
                                         ping_timeout=10,
                                         close_timeout=5 ):
                await self.__result_future
        else:
            await self._comm_mgr.process_messages( )
            #self._comm_task = asyncio.create_task( self._comm_mgr.process_messages( ) )
            #self._comm_task.add_done_callback( self._on_comm_task_done )
            #await self.__result_future

        try:
            return self.result( )
        finally:
            self._finish_session( )

    def _finish_session( self ):
        '''The GUI has ended for good (the result is in): keep the imager's history,
        then close a remote session -- its worker and kernel (design step 5).  A
        connection that only dropped does not come here (connection_closed_handler):
        the session lives on for the frontend to reconnect.  A local session is
        left as it was.'''
        session = self._clean.get( 'session' )
        if session is None or self.__history is not None:
            return
        try:
            self.__history = session.log( True )
        except Exception:
            logger.debug( "interactive clean: no history from the imager", exc_info=True )
            self.__history = [ ]
        if getattr( session, 'connection', None ) is not None:
            try:
                session.close( )
            except Exception:
                logger.warning( "interactive clean: closing the remote session failed", exc_info=True )

    #: seconds between progress updates while a cycle runs
    PROGRESS_INTERVAL = 1.0
    #: the status line's height (px): the clean buttons' (``cheight``), two
    #: lines of text; more scrolls inside it (notes §74)
    STATUS_HEIGHT = 40

    async def _report_progress( self, label ):
        '''While a cycle runs: every ``PROGRESS_INTERVAL`` seconds the session's
        progress (``ImagingSession.progress``: tclean's log, read where the
        imager runs) is sent to the browser for the status line.  The elapsed
        time changes every update, so the line shows that the cycle is being
        followed; the log's phase, channels, iterations and peak residual show
        that tclean works.  Cancelled when the cycle ends.'''
        session = self._clean['session']
        progress = getattr( session, 'progress', None )
        from cubevis.imaging import describe_progress
        while True:
            await asyncio.sleep( self.PROGRESS_INTERVAL )
            try:
                snapshot = progress( ) if callable( progress ) else None
                ### the short form fits the status line's fixed two lines (a growing status
                ### line resized the image, notes §74); the whole of it is the tooltip
                full = html_escape( describe_progress( snapshot, label ), quote=True )
                short = html_escape( describe_progress( snapshot, label, short=True ) )
                await self._pipe['progress'].send( self._progress_id,
                                                   { 'text': f'<span title="{full}">{short}</span>',
                                                     'progress': snapshot } )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug( "interactive clean: progress update failed", exc_info=True )

    def _cycle_error( self, failure ):
        '''The reply to a clean button when the cycle could not run or failed:
        ``result='error'`` with a message for the status line (the browser's
        ``update_gui``), the stop code ``(-1, -1)`` and the imager's log so far.
        ``failure`` is the message, or the exception (logged with its
        traceback here; a remote one carries the worker's).'''
        if isinstance( failure, BaseException ):
            logger.error( "interactive clean: the cycle failed", exc_info=failure )
            text = str( failure ).split( "\n--- remote traceback ---" )[0]
            if type( failure ).__name__ not in ( 'RemoteWorkerDiedError', 'RemoteKernelLostError' ):
                text = f"{type( failure ).__name__}: {text}"
            text = f"{text} (details in the log of the Python session that started interactive clean)"
        else:
            text = str( failure )
        try:
            cmds = self._clean['session'].log( )
        except Exception:
            cmds = [ ]
        return dict( result='error', stopcode=[ -1, -1 ], cmd=cmds, convergence=None,
                     stopdesc=html_escape( text ) )

    def _setup( self ):
        self.__reset( )

        def initialize_tclean( session ):

            stopdesc, stopcode, majordone, majorleft, iterleft, all_converge = session.start( )

            for imid, converge  in all_converge.items( ):
                #######################################################################################################
                ### gclean seems to return its internal state making it succeptable to modification... so we'll at  ###
                ### least start out with unique dictionaries.                                                       ###
                #######################################################################################################
                converge = copy.deepcopy(converge)

                imdetails = self._clean_targets[imid]
                imdetails['converge'] = converge

                if imdetails['converge'] is None or len(imdetails['converge'].keys()) == 0 or \
                    imdetails['converge']['major'] is None or imdetails['converge']['chan'] is None:
                    ###
                    ### gclean should provide argument checking (https://github.com/casangi/casagui/issues/33)
                    ### but currently gclean can be initialized with bad arguments and it is not known until
                    ### the initial calls to tclean/deconvolve
                    ###
                    raise RuntimeError(f'''gclean failure "%s" not returned: {imdetails["converge"]}''' % ('major' if imdetails['converge']['major'] is None else 'chan'))

            self._clean['cmds'].extend(self._clean['session'].log( ))

            self._initial_clean_params['nmajor'] = majorleft
            self._initial_clean_params['niter'] = iterleft
            self._initial_clean_params['cycleniter'] = self._init_values["cycleniter"]
            self._initial_clean_params['threshold'] = self._init_values["threshold"]
            self._initial_clean_params['cyclefactor'] = self._init_values["cyclefactor"]
            self._initial_clean_params['gain'] = self._init_values["gain"]
            self._initial_clean_params['nsigma'] = self._init_values["nsigma"]

            self._init_values["convergence_state"]['convergence'][imid] = imdetails['converge']['chan']
            self._init_values["convergence_state"]['cyclethreshold'][imid] = imdetails['converge']['major']['cyclethreshold']

            return (stopdesc, stopcode, majordone, majorleft, iterleft)


        self._clean['cmds'] = []

        stopdesc, stopcode, majordone, majorleft, iterleft = initialize_tclean(self._clean['session'])


        self._clean['last-success'] = dict( result='converged' if stopcode[0] else 'update', stopcode=stopcode, cmd=self._clean['cmds'],
                                            convergence=self._init_values["convergence_state"]['convergence'],
                                            iterdone=0, iterleft=iterleft,
                                            majordone=majordone, majorleft=majorleft,
                                            cyclethreshold=self._init_values["convergence_state"]['cyclethreshold'],
                                            stopdesc=stopdesc )

        ###
        ### The session's state for a page that connects later (session_state( )): no cycle
        ### run yet, so the GUI as built is right.
        ###
        self._clean['controls'] = None
        self._clean['last-result'] = None
        self._clean['running'] = False
        self._clean['log'] = list( self._clean['cmds'] )

        ### Must occur AFTER initial "next" call to gclean(s)
        self._init_pipes()

    ###
    ### The companion output (case B) -- shared parts: cubevis.bokeh.state._companion
    ###
    def enable_companion( self ):
        '''Show the companion with the GUI (InteractiveCleanNotebook, outside Colab:
        a Colab kernel can write only its running cell's output).'''
        self._companion_on = True

    def _companion_state( self ):
        '''The companion's state JSON: what its picture is of.'''
        return { 'app': 'iclean', 'version': 1, 'key': self._companion_key,
                 'imagename': self._companion_subject, 'saved': self._companion_saved }

    def _companion_bundle( self ):
        return _companion.companion_bundle( self._companion_key, 'iclean', self._companion_subject,
                                            self._companion_state( ), self._companion_png, self._companion_saved )

    def _companion_for_show( self ):
        '''``Showable.set_companion``'s callable.'''
        return self._companion_bundle( ), self._companion_key

    def _handle_companion( self, msg, context=None ):
        '''The page's side of the companion: ``{}`` when it loads (is there a companion
        to keep up to date?), ``{png: ...}`` with a new picture.'''
        png = msg.get( 'png' ) if isinstance( msg, dict ) else None
        if png is not None and self._companion_on and _companion.png_acceptable( png ):
            self._companion_png = png
            self._companion_saved = _companion.stamp( )
            _companion.update_companion( self._companion_bundle( ), self._companion_key )
        return { 'status': 'ok', 'companion': self._companion_on }

    def _handle_save_prefs( self, msg, context=None ):
        '''"Save my defaults..." (2026-12-06): *msg* has ``palette`` (the colormap menu's
        name), ``statistics`` (``'channel'`` / ``'mask'``, absent without a mask) and ``path``
        (empty: the file in use).  Writes the ``iclean`` group only, only what differs from
        the layer below (``prefs.save_prefs``); says what was written and where, or why not.'''
        from pathlib import Path
        from cubevis.toolbox.visplot import prefs as _prefs
        from cubevis.bokeh.state import default_palette
        msg = msg if isinstance( msg, dict ) else { }
        values = { }
        palette = msg.get( 'palette' )
        if palette:
            ### the default colormap is "no choice": later defaults still reach it
            values['palette'] = None if palette == default_palette( ) else palette
        if msg.get( 'statistics' ) in _prefs.ICLEAN_STATISTICS:
            values['statistics'] = msg['statistics']
        path = msg.get( 'path' ) or self._prefs.save_path or self._prefs.user_path or _prefs.user_prefs_path( )
        path = Path( path ).expanduser( )
        try:
            _prefs.save_prefs( path, { 'iclean': values }, groups=( 'iclean', ),
                               baseline=_prefs.baseline_for( path, self._prefs.user_path ) )
        except ( _prefs.PrefError, OSError ) as exc:
            logger.warning( "iclean: saving preferences failed", exc_info=True )
            return { 'status': 'error', 'message': f"Not saved: {exc}" }
        self._prefs.save_path = path
        message = f"Saved the colormap{' and the statistics mode' if 'statistics' in values else ''} as defaults in {path}"
        user = self._prefs.user_path
        if user is None or path.resolve( ) != Path( user ).resolve( ):
            ### only the user file is read without being named (no hidden functionality)
            message += f"; to use it, give prefs='{path}' or set CUBEVIS_PREFS"
        return { 'status': 'ok', 'path': str( path ), 'message': message }

    def session_state( self ):
        '''What a page connecting to this session needs to bring its controls up to
        date (issue 1 of ``devel/notes/drs/review/issue35_spinoffs.md``): the GUI it
        loads is the one built at ``show()`` -- a saved notebook's output as first
        rendered, or the kernel-side models for ``show(redisplay=True)`` -- because
        the browser's changes never reach those models.  The kernel is the source
        of truth (``notebook_state_design.md``): what was never sent (a cycleniter
        typed but not used) is lost.

        ``controls``: the iteration and automask values the imager has, with niter
        and nmajor as left after the last cycle, or None before the first cycle;
        ``result``: the last cycle's reply (as the clean buttons get it, without
        its log lines); ``running``: a cycle is running; ``log``: the whole log.'''
        result = self._clean.get( 'last-result' )
        if result is not None:
            result = { k: v for k, v in result.items( ) if k != 'cmd' }
        return dict( controls=self._clean.get( 'controls' ), result=result,
                     running=bool( self._clean.get( 'running' ) ),
                     log=list( self._clean.get( 'log' ) or [ ] ) )

    def __retrieve_result( self ):
        '''If InteractiveCleanUI had a return value, it would be filled in as part of the
        GUI dialog between Python and JavaScript and this function would return it'''
        if isinstance(self._error_result,Exception):
            raise self._error_result
        elif self._error_result is not None:
            return self._error_result
        return { k: v['converge'] for k,v in self._clean_targets.items( ) }

    def result( self ):
        '''If InteractiveCleanUI had a return value, it would be filled in as part of the
        GUI dialog between Python and JavaScript and this function would return it'''
        if self.__result_future is None:
            raise RuntimeError( 'no interactive clean result is available' )

        if self.__result is None:
            ### restore returns full return dictionary
            self.__result_from_gui = self.__result_future.result( )
            self.__result = self._clean['session'].restore( )

        return self.__result

    def masks( self ):
        '''Retrieves the masks which were used with interactive clean.

        Returns
        -------
        The standard ``cubevis`` cube region dictionary which contains two elements
        ``masks`` and ``polys``.

        The value of the ``masks`` element is a dictionary that is indexed by
        tuples of ``(stokes,chan)`` and the value of each element is a list
        whose elements describe the polygons drawn on the channel represented
        by ``(stokes,chan)``. Each polygon description in this list has a
        polygon index (``p``) and a x/y translation (``d``).

        The value of the ``polys`` element is a dictionary that is indexed by
        polygon indexes. The value of each polygon index is a dictionary containing
        ``type`` (whose value is either ``'rect'`` or ``'poly``) and ``geometry``
        (whose value is a dictionary containing ``'xs'`` and ``'ys'`` (which are
        the x and y coordinates that define the polygon).

        This can be converted to other formats with ``cubevis.utils.convert_masks``.
        '''
        return copy.deepcopy(self._mask_history)    ## don't allow users to change history

    def history( self ):
        '''Retrieves the commands used during the interactive clean session.

        Returns
        -------
        list[str]  tclean calls made during the interactive clean session.
        '''
        if self.__history is not None:
            return self.__history                   ### kept when the session was closed
        return self._clean['session'].log( True )

    def _initialize_javascript( self ):
        self._js = { ### initialize state
                     ### --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- ---
                     ### -- "logbutton" is a random GUI model which can be used to locate the     --
                     ### --  appstate that is used storing state                                  --
                     ### --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- ---
                     'initialize':      '''const appstate = Bokeh.find.appState(logbutton)
                                           if ( ! appstate.ic_initialized ) {
                                               console.log(`casalib version: ${casalib.version}`)
                                               appstate.image_name = initial_image
                                               appstate.ic_initialized = true
                                               appstate.window_closed = false
                                               // Leaving the page ends the session in a browser tab only
                                               // (2026-11-25).  In a notebook the session lives in the kernel:
                                               // a reload or a reopened notebook carries it on, so leaving the
                                               // page must not stop it.  And 'pagehide', not 'beforeunload',
                                               // which can be cancelled ("Leave site?" -> Stay, a link that is
                                               // a download) after this had already stopped the session.
                                               if ( stop_on_unload ) {
                                                   window.addEventListener( 'pagehide',
                                                                            function (e) {
                                                                                // if the window is already closed this message is never
                                                                                // delivered (unless interactive clean is called again then
                                                                                // the event shows up in the newly created control pipe)
                                                                                if ( appstate.window_closed == false ) {
                                                                                    ctrl_pipe.send( ids['stop'],
                                                                                                    { action: 'stop', value: { } },
                                                                                                      undefined ) } } )
                                               }
                                           }''',

                     ### --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- ---
                     ### -- flux_src._convergence_data is used to store the complete                              --
                     ### --                                                                                       --
                     ### -- The "Insert here ..." code seems to be called when when the stokes plane is changed   --
                     ### -- but there have been no tclean iterations yet...                                       --
                     ### --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- --- ---
                     'update-converge': '''function updateAxisRange(source, range_obj, axis_obj, axis_name) {
                                               const data = source.data;
                                               const values = data['values'];

                                               if (values.length === 0) return;

                                               // Calculate data bounds
                                               const min_val = Math.min(...values);
                                               const max_val = Math.max(...values);

                                               // Add padding (10% of range, with minimum padding)
                                               const span = max_val - min_val;
                                               const padding = max_val != min_val ? Math.max(span * 0.1, Math.abs(max_val * 0.02)) : Math.abs(max_val * 0.1);

                                               // Update range
                                               range_obj.start = min_val - padding;
                                               range_obj.end = max_val + padding;

                                               // Ensure ranges are valid (non-zero span)
                                               if ( range_obj.end - range_obj.start < 1e-10 ) {
                                                   const center = range_obj.start
                                                   if ( Math.abs(center) < 1e-10 ) {
                                                       // If center is essentially 0
                                                       range_obj.start = -0.1
                                                       range_obj.end = 1.0
                                                   } else {
                                                       const span = Math.max(Math.abs(center * 0.2), 0.1)
                                                       range_obj.start = center - span
                                                       range_obj.end = center + span
                                                   }
                                               }

                                               // Optional: Update tick density
                                               if (axis_obj && axis_obj.ticker) {
                                                   const new_span = range_obj.end - range_obj.start;
                                                   if (new_span < 10) {
                                                       axis_obj.ticker.desired_num_ticks = 8;
                                                   } else if (new_span < 100) {
                                                       axis_obj.ticker.desired_num_ticks = 10;
                                                   } else {
                                                       axis_obj.ticker.desired_num_ticks = 6;
                                                   }
                                               }
                                           }

                                           function update_convergence_single( target, data ) {
                                               const pos = target.src.cur_chan
                                               const imdata = data.get(pos[1]).get(pos[0])
                                               //  chan----------------^^^^^^      ^^^^^^----stokes
                                               const iterations = imdata.iterations
                                               const peakRes = imdata.peakRes
                                               const cyclethreshold = imdata.cycleThresh
                                               const modelFlux = imdata.modelFlux
                                               const stopCode = imdata.stopCode
                                               const stopDesc = imdata.stopCode.map( code => stopdescmap.has(code) ? stopdescmap.get(code): "" )
                                               target.residual.source.data = { iterations, cyclethreshold, stopDesc, values: peakRes, type: Array(iterations.length).fill('residual') }
                                               target.flux.source.data = { iterations, cyclethreshold, stopDesc, values: modelFlux, type: Array(iterations.length).fill('flux') }
                                               target.cyclethreshold.data = { iterations, values: cyclethreshold }
                                               updateAxisRange( target.flux.source, target.flux.range, target.flux.axis, 'Flux' )
                                               updateAxisRange( target.residual.source, target.residual.range, target.residual.axis, 'Residual' )
                                           }

                                           function update_convergence( recurse=false ) {
                                               let convdata
                                               if ( hasprop(appstate,'convergence_data') ) {
                                                   convdata = appstate.convergence_data
                                               } else {
                                                   if ( ! recurse ) {
                                                       /** fetch convergence state because it is missing from last clean exeuction **/
                                                       ctrl.converge.pipe.send( ctrl.converge.id, { action: 'retrieve' },
                                                                                (msg) => { if ( hasprop( msg.result, 'convergence' ) ) {
                                                                                               appstate.convergence_data = { convergence: msg.result.convergence,
                                                                                                                             cyclethreshold: msg.result.cyclethreshold }
                                                                                               update_convergence(true)
                                                                                           } } )
                                                   } else { console.log( 'INTERNAL ERROR: fetching convergence data failed' ) }
                                                   return
                                               }

                                               Object.entries(images_state).map(
                                                   ([k,v],i) => { update_convergence_single(v,convdata.convergence[k]) } )
                                           }''',

                     'clean-refresh':   '''function refresh( clean_msg ) {
                                               const itobj = Object.entries(images_state)[0][1].iteration
                                               let stokes = 0    // later we will receive the polarity
                                                                 // from some widget mechanism...
                                               if ( clean_msg !== undefined ) {
                                                   if ( 'iterleft' in clean_msg ) {
                                                       itobj.niter.value = '' + clean_msg['iterleft']
                                                   } else if ( clean_msg !== undefined && 'iterdone' in clean_msg ) {
                                                       const remaining = parseInt(itobj.niter.value) - parseInt(clean_msg['iterdone'])
                                                       itobj.niter.value = '' + (remaining < 0 ? 0 : remaining)
                                                   }

                                                   if ( 'majorleft' in clean_msg ) {
                                                       itobj.nmajor.value = '' + clean_msg['majorleft']
                                                   } else if ( 'majordone' in clean_msg ) {
                                                       const nm = parseInt(itobj.nmajor.value)
                                                       if ( nm != -1 ) {
                                                           const remaining = nm - parseInt(clean_msg['majordone'])
                                                           itobj.nmajor.value = '' + (remaining < 0 ? 0 : remaining)
                                                       } else itobj.nmajor.value = '' + nm          // nmajor == -1 implies do not consider nmajor in stop decision
                                                   }

                                                   if ( hasprop(clean_msg,'convergence') && clean_msg.convergence != null ) {
                                                       appstate.convergence_data = { convergence: clean_msg.convergence,
                                                                                     cyclethreshold: clean_msg.cyclethreshold }
                                                   }
                                               }

                                               // All images must be updated... without this no images are updated
                                               casalib.map( (im,state) => state.src.refresh( msg => {
                                                   if ( 'stats' in msg ) state.src.update_statistics( msg.stats )
                                               } ), images_state )
                                               // Update convergence plot...
                                               update_convergence( )
                                           }''',

                       ###
                       ### enabling/disabling tools in imdetails['gui']['image']['fig'].toolbar.tools does not seem to not work
                       ###     imdetails['gui']['image']['fig'].toolbar.tools.tool_name (e.g. "Box Select", "Lasso Select")
                       ###
                       ### By design, images_state[*].automask.*/images_state[*].iteration.* are singletons which only need
                       ### to be disabled once...
                       ###
                       'clean-disable': '''function disable( with_stop ) {
                                               const amobj = Object.entries(images_state)[0][1].automask
                                               Object.entries(amobj).map(
                                                   ([k,v],i) => { if ( hasprop(v,'disabled') ) v.disabled = true } )
                                               const itobj = Object.entries(images_state)[0][1].iteration
                                               Object.entries(itobj).map(
                                                   ([k,v],i) => { if ( hasprop(v,'disabled') ) v.disabled = true } )
                                               Object.entries(images_state).map(
                                                   ([k,v],i) => {
                                                       v.img.disabled = true
                                                       if ( v.spectrum ) v.spectrum.disabled = true
                                                       v.src.disable_masking( )
                                                       v.src.disable_pixel_update( )
                                                       Object.entries(v.navi).map(
                                                           ([k1,v1],i1) => { if ( hasprop(v1,'disabled') ) v1.disabled = true }
                                                       )
                                                   }
                                               )
                                               clean_ctrl.continue.disable_add_sub.disabled = true
                                               clean_ctrl.continue.disabled = true
                                               clean_ctrl.finish.disabled = true
                                               clean_ctrl.stop.disabled = with_stop
                                           }''',

                       'clean-enable':  '''function enable( only_stop ) {
                                               const amobj = Object.entries(images_state)[0][1].automask
                                               Object.entries(amobj).map(
                                                   ([k,v],i) => { if ( hasprop(v,'disabled') ) v.disabled = false } )
                                               const itobj = Object.entries(images_state)[0][1].iteration
                                               Object.entries(itobj).map(
                                                   ([k,v],i) => { if ( hasprop(v,'disabled') ) v.disabled = false } )
                                               Object.entries(images_state).map(
                                                   ([k,v],i) => {
                                                       v.img.disabled = false
                                                       if ( v.spectrum ) v.spectrum.disabled = false
                                                       v.src.enable_masking( )
                                                       v.src.enable_pixel_update( )
                                                       Object.entries(v.navi).map(
                                                           ([k1,v1],i) => { if ( hasprop(v1,'disabled') ) v1.disabled = false } )
                                                   } )

                                               clean_ctrl.stop.disabled = false
                                               if ( ! only_stop ) {
                                                   clean_ctrl.continue.disable_add_sub.disabled = false
                                                   clean_ctrl.continue.disabled = false
                                                   clean_ctrl.finish.disabled = false
                                               }
                                           }''',


                       'clean-status-update': '''function update_status( status ) {
                                               const stopstr = [ 'Zero stop code',
                                                                 'Iteration limit hit',
                                                                 'Force stop',
                                                                 'No change in peak residual across two major cycles',
                                                                 'Peak residual increased by 3x from last major cycle',
                                                                 'Peak residual increased by 3x from the minimum',
                                                                 'Zero mask found',
                                                                 'No mask found',
                                                                 'N-sigma or other valid exit criterion',
                                                                 'Stopping criteria encountered',
                                                                 'Unrecognized stop code' ]
                                               if ( typeof status === 'number' ) {
                                                   images_state[appstate.image_name]['status'].text =
                                                       '<p>' +
                                                       stopstr[ status < 0 || status >= stopstr.length ?
                                                                stopstr.length - 1 : status ] +
                                                       '</p>'
                                               } else {
                                                   images_state[appstate.image_name]['status'].text = `<p>${status}</p>`
                                               }
                                           }''',

                       'iter-gui-update': '''function get_update_dictionary( ) {
                                                  //const amste = images_state[appstate.image_name]['automask']
                                                  //const clste = images_state[appstate.image_name]['iteration']
                                                  // Assumption is that there is ONE set of iteration and automask updates
                                                  // for ALL imaging fields...
                                                  const amobj = Object.entries(images_state)[0][1].automask
                                                  const automask = amobj.active ?
                                                                   Object.entries(amobj).reduce(
                                                                       (acc,[k1,v1]) => { if ( hasprop(v1,'value') ) acc[k1] = v1.value; return acc },
                                                                       { dogrowprune: amobj.dogrowprune.active,
                                                                         fastnoise: amobj.fastnoise.active,
                                                                         active: true }
                                                                   ) : { }
                                                  const itobj = Object.entries(images_state)[0][1].iteration
                                                  const iteration = Object.entries(itobj).reduce(
                                                                        (acc,[k1,v1]) => { if ( hasprop(v1,'value') ) acc[k1] = v1.value; return acc },
                                                                        { }
                                                                    )

                                                  const masks = Object.entries(images_state).reduce( (acc,[k,v]) => { acc[k] = v.src.masks( ); return acc }, { } )
                                                  const breadcrumbs = Object.entries(images_state).reduce( (acc,[k,v]) => { acc[k] = v.src.breadcrumbs( ); return acc }, { } )
                                                  return { iteration, automask, masks, breadcrumbs, current_image: appstate.image_name }
                                           }
                                           function update_log( log_lines ) {
                                               let b = logbutton
                                               b._log = b._log.concat( log_lines )
                                               if ( b._window && ! b._window.closed ) {
                                                   for ( const line of log_lines ) {
                                                       const p = b._window.document.createElement('p')
                                                       p.appendChild( b._window.document.createTextNode(line) )
                                                       b._window.document.body.appendChild(p)
                                                   }
                                               }
                                           }
                                           function update_gui( msg ) {
                                               state.cycle_running = false        // the cycle's own result: no more progress
                                               const itobj = Object.entries(images_state)[0][1].iteration
                                               if ( msg.result === 'error' ) {
                                                   // ************************************************************************************
                                                   // ******** error occurs and is signaled by _gclean, e.g. exception in gclean  ********
                                                   // ************************************************************************************
                                                   state.mode = 'interactive'
                                                   clean_ctrl.stop.button_type = "danger"
                                                   enable(false)
                                                   state.stopped = false
                                                   update_status( msg.stopdesc ? msg.stopdesc : 'An internal error has occurred' )
                                                   if ( 'cmd' in msg ) {
                                                       update_log( msg.cmd )
                                                   }
                                               } else if ( msg.result === 'no-action' ) {
                                                   update_status( msg.stopdesc ? msg.stopdesc : 'nothing done' )
                                                   enable( false )
                                                   if ( 'cmd' in msg ) {
                                                       update_log( msg.cmd )
                                                   }
                                               } else if ( msg.result == 'converged' ) {
                                                   state.mode = 'interactive'
                                                   clean_ctrl.stop.button_type = "danger"
                                                   enable(false)
                                                   state.stopped = false
                                                   update_status( msg.stopdesc ? msg.stopdesc : 'stopping criteria reached' )
                                                   if ( 'cmd' in msg ) {
                                                       update_log( msg.cmd )
                                                   }
                                                   refresh( msg )
                                               } else if ( msg.result === 'update' ) {
                                                   if ( 'cmd' in msg ) {
                                                       update_log( msg.cmd )
                                                   }
                                                   refresh( msg )
                                                   // stopcode[0] == 1: iteration limit hit
                                                   // stopcode[0] == 9: major cycle limit hit
                                                   // *******************************************************************************************
                                                   // ******** perhaps the user should not be locked into exiting after the limit is hit ********
                                                   // *******************************************************************************************
                                                   //state.stopped = state.stopped || (msg.stopcode[0] > 1 && msg.stopcode[0] < 9) || msg.stopcode[0] == 0
                                                   state.stopped = false
                                                   if ( state.mode === 'interactive' && ! state.awaiting_stop ) {
                                                       clean_ctrl.stop.button_type = "danger"
                                                       update_status( msg.stopdesc ? msg.stopdesc : 'stopcode' in msg ? msg.stopcode[0] : -1 )
                                                       if ( ! state.stopped ) {
                                                           enable( false )
                                                       } else {
                                                           disable( false )
                                                       }
                                                   } else if ( state.mode === 'continuous' && ! state.awaiting_stop ) {
                                                       if ( ! state.stopped && itobj.niter.value > 0 && (itobj.nmajor.value > 0 || itobj.nmajor.value == -1) ) {
                                                           // *******************************************************************************************
                                                           // ******** 'niter.value > 0 so continue with one more iteration                      ********
                                                           // ******** 'nmajor.value' == -1 implies do not consider nmajor in stop consideration ********
                                                           // *******************************************************************************************
                                                           progress_watch( )
                                                           ctrl_pipe.send( ids[cb_obj.origin.name],
                                                                           { action: 'finish',
                                                                             value: get_update_dictionary( ) },
                                                                           update_gui )
                                                       } else if ( ! state.stopped  ) {
                                                           // *******************************************************************************************
                                                           // ******** 'niter.value <= 0 so iteration should stop                                ********
                                                           // *******************************************************************************************
                                                           state.mode = 'interactive'
                                                           clean_ctrl.stop.button_type = "danger"
                                                           enable(false)
                                                           state.stopped = false
                                                           update_status( msg.stopdesc ? msg.stopdesc : 'stopping criteria reached' )
                                                       } else {
                                                           state.mode = 'interactive'
                                                           clean_ctrl.stop.button_type = "danger"
                                                           enable(false)
                                                           state.stopped = false
                                                           update_status( msg.stopdesc ? msg.stopdesc : 'stopcode' in msg ? msg.stopcode[0] : -1 )
                                                       }
                                                   }
                                               } else if ( msg.result === 'error' ) {
                                                   img_src.drop_breadcrumb('E')
                                                   if ( 'cmd' in msg ) {
                                                       update_log( msg.cmd )
                                                   }
                                                   state.mode = 'interactive'
                                                   clean_ctrl.stop.button_type = "danger"
                                                   state.stopped = false
                                                   update_status( 'stopcode' in msg ? msg.stopcode[0] : -1 )
                                                   enable( false )
                                               }
                                           }''',

                       'clean-wait':    '''function wait_for_tclean_stop( msg ) {
                                               state.cycle_running = false
                                               state.mode = 'interactive'
                                               clean_ctrl.stop.button_type = "danger"
                                               enable( false )
                                               state.awaiting_stop = false
                                               update_status( 'user requested stop' )
                                           }''',

                       ### a page connecting to a running session (issue 1 of issue35_spinoffs.md): the
                       ### kernel's state replaces the GUI as built at show( ).  Asked on the convergence
                       ### pipe, answered at once; if a cycle is running (started from a page since
                       ### gone), the controls stay disabled and the same question goes on the control
                       ### pipe, where it waits behind the cycle (the comm's lock) and so is answered
                       ### with the state after it.  A Finish that was running stops after that cycle:
                       ### its loop ran in the page that went away.
                       'session-restore': '''function apply_controls( s ) {
                                               const itobj = Object.entries(images_state)[0][1].iteration
                                               const amobj = Object.entries(images_state)[0][1].automask
                                               if ( s.controls ) {
                                                   Object.entries( s.controls.iteration || { } ).forEach( ([k,v]) => {
                                                       if ( itobj[k] && hasprop(itobj[k],'value') ) itobj[k].value = '' + v } )
                                                   Object.entries( s.controls.automask || { } ).forEach( ([k,v]) => {
                                                       const w = amobj[k]
                                                       if ( ! w ) return
                                                       if ( typeof v === 'boolean' ) { if ( hasprop(w,'active') ) w.active = v }
                                                       else if ( hasprop(w,'value') ) w.value = '' + v } )
                                               }
                                           }
                                           function apply_session( s ) {
                                               apply_controls( s )
                                               if ( s.log && s.log.length ) logbutton._log = s.log
                                               const r = s.result
                                               if ( r ) {
                                                   if ( r.result === 'error' ) {
                                                       update_status( r.stopdesc ? r.stopdesc : 'An internal error has occurred' )
                                                   } else {
                                                       update_status( r.stopdesc ? r.stopdesc : 'stopcode' in r ? r.stopcode[0] : -1 )
                                                       refresh( r )
                                                   }
                                               }
                                           }
                                           ctrl.converge.pipe.send( ctrl.converge.id, { action: 'session' }, ( s ) => {
                                               if ( ! s || typeof s !== 'object' || ! ( 'running' in s ) ) return
                                               if ( s.running ) {
                                                   apply_controls( s )     // the running cycle's settings
                                                   disable( true )
                                                   update_status( 'a cycle started before this page was loaded is running' )
                                                   progress_watch( )
                                                   ctrl_pipe.send( ids['session'], { action: 'session' }, ( s2 ) => {
                                                       state.cycle_running = false
                                                       if ( s2 && typeof s2 === 'object' ) apply_session( s2 )
                                                       enable( false )
                                                   } )
                                               } else apply_session( s )
                                           } )''',

                       ### progress of a running cycle (design step 4b): Python pushes the status line
                       ### about once a second while a cycle runs (_report_progress); shown only while
                       ### a cycle runs, so an update arriving after the cycle's result is dropped
                       'clean-progress': '''function progress_watch( ) {
                                               state.cycle_running = true
                                               if ( ! state.progress_registered && progress_pipe ) {
                                                   state.progress_registered = true
                                                   progress_pipe.register( progress_id, ( msg ) => {
                                                       if ( state.cycle_running && msg && msg.text ) update_status( msg.text )
                                                       return { }
                                                   } )
                                               }
                                           }''',
        }
