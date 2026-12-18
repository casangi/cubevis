########################################################################
#
# Copyright (C) 2021,2022,2025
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
'''cubevis provides a number of python command line tools which can be
used to build GUI applications for astronomy. It also contains some
applications turn-key applications'''

###
### Useful for debugging -- the default libraries can be set with
###     'set_cubevis_lib(...)' which accepts only keyword parameters.
###     The parameters represent the JavaScript libraries used by
###     cubevis. The parameters are 'bokeh', 'bokeh_widgets',
###     'bokeh_tables', 'casalib', 'cubevisjs'. "{JSLIB}" is substituted
###     with the actual path to "cubvis/__js__", so for example:
###
#from cubevis.bokeh import set_cubevis_lib
#set_cubevis_lib( bokeh_tables="{JSLIB}/bokeh-tables-3.6.1.js", cubevisjs=... )

import os as _os
import logging as _logging

logger = _logging.getLogger('cubevis')
_handler = _logging.StreamHandler()
_formatter = _logging.Formatter('[%(name)s] %(levelname)s: %(message)s')
_handler.setFormatter(_formatter)
logger.addHandler(_handler)
logger.propagate = False

# avoid duplicate log messages
if _os.getenv('CUBEVIS_DEBUG', '').lower() in ('1', 'true', 'yes', 'on'):
    logger.setLevel(_logging.DEBUG)
else:
    logger.setLevel(_logging.INFO)

# The applications are imported on first use (PEP 562), not here: importing
# them pulls in bokeh, dask, xarray and casatools (about 5 s), which
# ``python -m cubevis.setup`` and other light tools do not need
# (2026-10-19).  ``from cubevis import visplot`` and ``cubevis.iclean`` work
# as before.
# ``cubevis.docs()`` (cubevis/_docs.py) is imported the same way, by name, so
# the kernel fingerprint's import closure does not include it (2026-11-17).
_LAZY_APPS = {"iclean": ".private.apps", "visplot": ".private.apps", "calplot": ".private.apps",
              "vispanel": ".private.apps", "docs": "._docs"}


def __getattr__(name):
    if name in _LAZY_APPS:
        import importlib
        mod = importlib.import_module(_LAZY_APPS[name], __name__)
        value = getattr(mod, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_LAZY_APPS))

def xml_interface_defs( ):
    '''This function may eventually return XML files for use in generating casashell bindings. An
       indentically named function provided by casatasks allows cubevis to generate an
       interactive clean task interface using the tclean XML file from casatasks.
    '''
    return { }

__mustache_interface_templates__ = { 'iclean': _os.path.join( _os.path.dirname(__file__), "private", "casashell", "iclean.mustache" ) }
def mustache_interface_templates( ):
    '''This provides a list of mustache files provided by cubevis. It may eventually allow
       casashell to generate all of its bindings at startup time. This would allow casashell
       to be consistent with any version of casatasks that is availale.
    '''
    return __mustache_interface_templates__
