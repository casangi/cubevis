########################################################################
#
# Copyright (C) 2026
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
'''Calibration applied on the fly (stage A0), beside ``cubevis.imaging``.

What visplot's "corrected (on the fly)" uses: the calibrated data of a
selection, made by CASA's own code into a scratch MS that visplot's arcae
reader opens.  The user's MS is never written.

* ``ApplySpec`` -- what to apply: ``ApplyEntry`` lines of CASA's Cal
  Library (read and written as text; made from ``applycal``'s arguments;
  ``describe()`` checks them against the tables first).
* ``Selection`` -- which data, in CASA's selection syntax.
* ``CalibrationEngine`` (protocol) and ``resolve_engine(name)`` --
  ``"CASA"``: ``mstransform`` with the Cal Library (``_casa``); another
  NAME: a module ``_calengine_NAME``.
* ``LocalCalibrationSession`` -- an engine here, its results cached by
  (MS, Cal Library, the tables' last change, selection).

No Bokeh, and no CASA at import.  The design: the project notes,
``calplot_c1_proposal_2026-12-15.md`` section 7.2.
'''
from ._spec import ApplyEntry, ApplySpec
from ._engine import CalibrationEngine, CorrectedData, Selection, resolve_engine
from ._session import LocalCalibrationSession, as_spec

__all__ = ["ApplyEntry", "ApplySpec", "CalibrationEngine", "CorrectedData", "Selection",
           "resolve_engine", "LocalCalibrationSession", "as_spec"]
