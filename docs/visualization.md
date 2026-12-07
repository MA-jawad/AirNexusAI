# Visualization page (11 Oct 2026)

`/visualization` (navigation: Visualization; "Viz" on phones) shows PM2.5 over space and
time, with the map on the left (70 %) and the controls on the right (30 %); on phones the map
is on top.

## Timeline

1. **The last 7 days with an estimate:** the daily kriged surface, the same as the Map page.
   It runs from 1 to 7 Oct while the live feed is paused.
2. **The forecast preview at +6, +12 and +24 h** after the newest data
   (`GET /api/v1/grid/heatmap/forecast?horizon=`). There is no forecast model for the map
   yet, so these frames are built from the station forecasts:
   - take the newest daily estimate;
   - multiply it by each station's change (XGBoost forecast ÷ the station's mean that
     day), spread by inverse distance, with ratios limited to 0.25–4;
   - krige the result like the daily surface (`pipeline/heatmap.forecast_cells`).

   The page labels these frames "Preview from the station forecasts". It does not go to
   3 days: the station forecasts stop at 24 h.

**Controls:** "Play" moves one frame per second and loops; "Reset to now" goes to the newest
day. The first visit loads all frames in the background, and they stay cached.

## Views and layers

- **3D extrusion:**
  - one square column per 0.05° cell (`lib/extrusion.ts`, loaded only when switched on);
  - height 300 m per µg/m³ (10 µg/m³ = 3 km), the same blue → red colours;
  - the camera tilts to 50°; the right mouse button or two fingers turn and tilt it;
  - **Wireframe** shows the edges only.
- **Particle flow:**
  - 1,400 particles drift with the frame's wind (`GET /api/v1/grid/wind`: the day's mean
    wind for daily frames, the forecast hour for forecast frames);
  - each lives 4–10 s and fades in and out;
  - the motion is sped up about 11,000 times (1 m/s ≈ 11 km per second on screen);
  - in 3D the particles ride on top of the columns;
  - without wind data for a frame the page says so.
- **Station pins:** on by default.
- **Wind vectors:** as on the Map page.
- **Statistics of the shown surface:**
  - mean and maximum PM2.5;
  - the number of 0.025° cells above 90 µg/m³ ("Poor" or worse, CPCB 24-h).
- **Legend:** the CPCB PM2.5 bands, the 3D height scale, and the wind and particle notes.

![3D view](screenshots/viz_3d.png)
