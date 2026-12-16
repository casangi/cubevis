"""How much do plotbandpass's atmosphere inputs change its curves?

Needs casatools (its ``atmosphere`` tool, which wraps the ATM library).
Mirrors plotbandpass's CalcAtm: initAtmProfile, initSpectralWindow,
setUserWH2O; transmission = exp(-airmass * (dry + wet)).

    python devel/tools/calplot/atm_sensitivity.py

Results of 2026-12-16 (casatools 6.7.6, ATM 1.0.0) are in
devel/notes/drs/calplot/plotbandpass_replacement.md, section 3.4.1.
"""
import time

import numpy as np
import casatools

qa = casatools.quanta()

ALMA = dict(alt=5059.0, P=555.0)    # plotbandpass's default geodetic height
VLA = dict(alt=2124.0, P=790.0)

BANDS = {
    "ALMA B3 84-116": ((84, 116), ALMA),
    "ALMA B6 211-275": ((211, 275), ALMA),
    "ALMA B7 275-373": ((275, 373), ALMA),
    "ALMA B9 602-720": ((602, 720), ALMA),
    "VLA Q 40-50": ((40, 50), VLA),
}


def calc(f0, f1, n=512, pwv=1.0, T=270.0, P=555.0, H=20.0, alt=5059.0,
         atmtype=3, airmass=1.2):
    """Transmission, sky temperature (K), dry and wet zenith opacity."""
    at = casatools.atmosphere()
    at.initAtmProfile(humidity=H, temperature=qa.quantity(T, "K"),
                      altitude=qa.quantity(alt, "m"),
                      pressure=qa.quantity(P, "mbar"), atmType=atmtype,
                      h0=qa.quantity(1.0, "km"),
                      maxAltitude=qa.quantity(60, "km"),
                      dP=qa.quantity(5.0, "mbar"), dPm=1.1)
    sep = (f1 - f0) / (n - 1)
    at.initSpectralWindow(1, qa.quantity(0.5 * (f0 + f1), "GHz"),
                          qa.quantity(n * sep, "GHz"), qa.quantity(sep, "GHz"))
    at.setUserWH2O(qa.quantity(pwv, "mm"))
    dry = np.array(at.getDryOpacitySpec(0)[1])
    wet = np.array(at.getWetOpacitySpec(0)[1]["value"])
    tebb = np.array(at.getTebbSkySpec(spwid=0)[1]["value"])
    at.done()
    tau = dry + wet
    trans = np.exp(-airmass * tau)
    tebb = tebb * (1 - np.exp(-airmass * tau)) / (1 - np.exp(-tau))
    return trans, tebb, dry, wet


def main():
    print("1. Each weather input alone, PWV 1 mm, airmass 1.2:")
    print("   max |d transmission| / max |d sky temperature|")
    for name, ((f0, f1), site) in BANDS.items():
        t0, k0, *_ = calc(f0, f1, **site)
        out = []
        for label, kw in [("T-15K", dict(T=255.0)), ("T+15K", dict(T=285.0)),
                          ("P-10", dict(P=site["P"] - 10)),
                          ("P+10", dict(P=site["P"] + 10)),
                          ("H 5%", dict(H=5.0)), ("H 60%", dict(H=60.0))]:
            t, k, *_ = calc(f0, f1, **{**site, **kw})
            out.append(f"{label} {np.abs(t - t0).max():.4f}/{np.abs(k - k0).max():.1f}K")
        print(f"   {name:16s} " + "  ".join(out))

    print("2. Atmosphere type (tropical, mid-latitude summer) against winter:")
    for name, ((f0, f1), site) in BANDS.items():
        ts = [calc(f0, f1, atmtype=a, **site)[0] for a in (1, 2, 3)]
        print(f"   {name:16s} {max(np.abs(a - ts[2]).max() for a in ts):.4f}")

    print("3. Wet opacity scaled from 1 mm against computed (PWV 0.7, 1.5, 3 mm):")
    for name, ((f0, f1), site) in BANDS.items():
        _, _, _, wet1 = calc(f0, f1, pwv=1.0, **site)
        err = 0.0
        for w in (0.7, 1.5, 3.0):
            _, _, d, wt = calc(f0, f1, pwv=w, **site)
            err = max(err, np.abs(np.exp(-1.2 * (d + wet1 * w))
                                  - np.exp(-1.2 * (d + wt))).max())
        print(f"   {name:16s} max |d transmission| {err:.6f}")

    print("4. Time per call:")
    for n in (64, 512):
        t = time.time()
        calc(275, 373, n=n, **ALMA)
        print(f"   {n} channels: {time.time() - t:.2f} s")


if __name__ == "__main__":
    main()
