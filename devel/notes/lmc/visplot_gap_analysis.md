Our Full Gap Analysis on Visplot will live here!

| **Feature** | **MSview** | **TVFLG** | **SPFLG** | **FTFLG** | **Visplot** |
| --- | --- | --- | --- | --- | --- |
| **View a MS** | Yes. Confirmed working for MSv2. Takes a while to load and progress is logged in the terminal CASA is running in, not in msview or CASA logger.| No. Requires FITS-formatting for aips. | No. Requires FITS-formatting for aips. | No. Requires FITS-formatting for aips. | Yes. Will support MSv2 and MSv4. Tested with MSv2. Have not found a file import option... |
| **Data Display Configurability** | Yes. Can select one or multiple **Fields, Spectral Windows, Times, UV ranges, Antennas, Correlations, Scans, Arrays, and ms selection expressions**. Scrolling through the menu is awful due to the small window and settings with dropdowns can potentially get altered.| Somewhat. Can select one or multiple **Baselines, Times, and Channels**. Can also toggle between **Amplitude and Phase, their RMS statistics, Differences from scan averages, and Polarizations**. | Same as TVFLG | Same as TVFLG, with the exception of Baseline selection; only **Times and Channels** can be toggled. | Yes. Can select one or multiple **Fields, Spectral Windows, Times, UV ranges, Antennas, Correlations, Scans, and Baselines**. Left side panel is very easy to understand. |
| **Axes Configurability** | Yes. Can define the axes as any of the following: **Time, Baseline, Channel, Correlation, Spectral Window**. | No. The axes are not able to be changed - they are always **Time vs. Baseline**.| No. The axes are not able to be changed - they are always **Time vs. Channel**. | Same as SPFLG | Yes. Can define the axes as any of the following: **Time, Baseline, Channel, Antenna** for the Raster Plot, and **Time, Channel, Frequency, UV Distance, U, V** for the Scatter Plot. |
| **Layout and Graphics Configurability** | Yes. Love the freedom with these settings. Can change the margins, background color, and number of displayed panels. Changes are applied realtime. The OK button just closes the window.| No. The menu is overlayed on top of the data, which negatively impacts readability. There is no option to change the graphics or number of plots. You can resize the plot. | Same as TVFLG | Same as TVFLG | Yes. Can change the number and orientation of plots and toggle Light and Dark mode. |
| **Flag Data** | Yes. Fine for small data, not recommended for large data sets. Can toggle whether your flag impacts all Times, Baselines, Channels, Correlations, Spectral Windows, and/or Antennas. Can undo One or All flags| Yes. Can flag a single pixel, a rectangle of area, baseline(s) in a time range, baseline(s) in a time range for a specific antenna, and a time range across all baselines. Process is same as SPFLG| Yes. Can flag a single pixel, a rectangle of area, channel(s) in a time range, and time(s) in a channel range. The process of creating a rectangle is a bit clunky. You can also specify what gets impacted by each flag (polarizations, sources, baselines, frequencies). | Same as SPFLG, with the exception of Baseline flagging rules; all baselines are impacted by default and this setting cannot change. | Yes. Can toggle whether your flag impacts all Baselines, Channels, Correlations, Spectral Windows, Fields, and/or the whole Scan. No option for Times or Antennas that I can see? The flag stores a Reason, and can Undo, Redo, or Clear flags. |
| **Draw Regions** | Yes. Can draw Rectangle, Point, Ellipse, Polygon, and Polyline.| No.| No. | No. | No. |
| **Plot Interactions** (Zoom and Pan) | Yes. These tools feel very clunky, as you do not pan in real time.| Somewhat. Allows you to zoom in increments, but the image only appears zoomed in while in flagging operations, making color enhancements, during image loading, and while setting the zoom (TVZOOM). Can also manually reload the window size to have different (zoomed in) dimensions. | Same as TVFLG | Same as TVFLG | Yes. Includes both Box Zoom and Wheel Zoom. |
| **Interactive Colormap Fiddling** | Yes. Can fiddle Shift/Slope as well as Brightness/Contrast. It is difficult to tell what each direction of the mouse will do to the colormap.| Yes. Similar to msview, has some preset colormaps to choose from, which can be further fiddled with by dragging your mouse (TVPSEUDO, TVPHLAME, OFMCOLOR - sets the color transfer function). It is difficult to control. | Same as TVFLG | Same as TVFLG | Yes, much better. Accessed in the panels settings. |
| **Ruler Drawing** | Yes. Would like a way for the measurement to persist after unclicking the mouse (does this exist?)| No. There is only information based on the location of your cursor during certain activities. | Same as TVFLG | Same as TVFLG | No. There is only information based on the location of your cursor. |
| **P/V Tool** | Yes. Have not been able to test.| No.| No. | No. | No. |
| **Animate the series of channels (or any of the axis options)** | Yes. Wish the Animator panel displayed more information, like units on whatever is being iterated through. I have to bring my cursor to the image to get any information.| Somewhat. Can manually iterate through plots of the available IFs and polarizations, but there is no auto-advancing feature.| Somewhat. Can manually iterate through plots of the available Baselines, but there is no auto-advancing feature. | No. | Yes. Navigate to the Grid layout option to hit Play on the Animation. |
| **Progress Loading Visibility** | Somewhat. The program appears to freeze with no indication of loading, but the terminal window shows the percentage of progress in real time.| Somewhat. There is a separate window (AIPS_MSGSRV) that prints update messages as SPFLG loads in. I have not seen any wait times when loading in changes to the plot. | Same as TVFLG | Same as TVFLG | Somewhat. There is a loading wheel when axes or field views have to be changed, but no update on the percent to completion. No progress shown for when visplot is opening, so large MS will take forever to open visplot with no info being shown to users. |


# Missing Features from visplot

**Lower Importance:**
- Draw regions
- Ruler drawing
- P/V tool
- Percent completion of progress loading
- Opening a new MS within the application
- Keyboard shortcuts
- User-defined size of axes labels

**Higher Importance:**
- Different flagging options
   - No option to flag all times or all antennas
- Different data display options​
   - No option to define an array or ms selection expression (like in msview) - determine if this gap is covered by other functionality​
   - Unsure if any of the top plot presets equate to SPFLG/FTFLG's Diff plots (Differences from scan averages)​