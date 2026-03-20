"""
LTE - 5G KML + Terrain Generator & Antenna Downtilt Calculator
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• Carga CSV: site,cell_name,azimuth,altura,h_beamwidth,v_beamwidth,
             tilt_mecanico,tilt_electrico,radio,latitude,longitude,Tipo
• Tipo MM  → 4 sub-sectores ±10°/±30° del azimuth, h_bw=15°
• Tipo SAO → 2 sub-sectores ±20° del azimuth, h_bw=33°
• Tres sectores por sitio (combo de selección de sitio)
• 3 gráficas de perfil de terreno (una por sector) en la parte inferior
• Todos los campos editables manualmente
• Vista única sin tabs
• Perfil de terreno real (OpenTopoData SRTM/ASTER)
• Mapa satellite con sectores dibujados
• Exportación KML compatible con Google Earth
"""

import dash
from dash import dcc, html, Input, Output, State, callback_context
from flask import request as flask_request, jsonify
import dash_bootstrap_components as dbc
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import numpy as np
import math
import requests
import io
import base64
import csv
from datetime import datetime
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib import colors as rl_colors
from reportlab.lib.units import cm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT

# ─────────────────────────────────────────────────────────────
# APP INIT
# ─────────────────────────────────────────────────────────────
app = dash.Dash(
    __name__,
    external_stylesheets=[
        dbc.themes.DARKLY,
        "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/5.15.4/css/all.min.css"
    ],
    suppress_callback_exceptions=True
)
app.title = "LTE-5G KML + Terrain Generator v3"

# PDF export handled via Dash dcc.Download callback



@app.server.route('/download-template')
def download_template():
    """Serve a sample CSV template with fictional data."""
    from flask import make_response
    csv_content = (
        "site,cell_name,azimuth,altura,h_beamwidth,v_beamwidth,tilt_mecanico,tilt_electrico,radio,latitude,longitude,Tipo\n"
        "SITE_EJEMPLO,CELL_A1,0,30,65,7,4,2,LTE,14.64821000,-90.58095000,NORMAL\n"
        "SITE_EJEMPLO,CELL_A2,120,30,65,7,4,2,LTE,14.64821000,-90.58095000,NORMAL\n"
        "SITE_EJEMPLO,CELL_A3,240,30,65,7,4,2,LTE,14.64821000,-90.58095000,NORMAL\n"
        "SITE_MM,CELL_B1,45,25,15,5,6,3,NR,14.65500000,-90.57200000,MM\n"
        "SITE_MM,CELL_B2,165,25,15,5,6,3,NR,14.65500000,-90.57200000,MM\n"
        "SITE_MM,CELL_B3,285,25,15,5,6,3,NR,14.65500000,-90.57200000,MM\n"
        "SITE_SAO,CELL_C1,90,35,33,7,5,2,LTE,14.63100000,-90.59400000,SAO\n"
        "SITE_SAO,CELL_C2,210,35,33,7,5,2,LTE,14.63100000,-90.59400000,SAO\n"
        "SITE_SAO,CELL_C3,330,35,33,7,5,2,LTE,14.63100000,-90.59400000,SAO\n"
    )
    resp = make_response(csv_content)
    resp.headers['Content-Type'] = 'text/csv; charset=utf-8'
    resp.headers['Content-Disposition'] = 'attachment; filename="template_terrain3.csv"'
    return resp

app.index_string = '''
<!DOCTYPE html>
<html>
    <head>
        {%metas%}
        <title>{%title%}</title>
        {%favicon%}
        {%css%}
    </head>
    <body>
        {%app_entry%}
        <footer>
            {%config%}
            {%scripts%}
            {%renderer%}
        </footer>
        <script>
        (function() {
            // No JS needed — PDF and KMZ handled by Dash callbacks
        })();
        </script>
        </script>
    </body>
</html>
'''

# ─────────────────────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────────────────────
EARTH_RADIUS = 6371000.0
D2R = math.pi / 180.0
R2D = 180.0 / math.pi

# Colors per sector
SECTOR_COLORS = ['#3498db', '#e74c3c', '#2ecc71']   # S1=blue, S2=red, S3=green

C = {
    'upper':   '#e74c3c',
    'central': '#f39c12',
    'lower':   '#00bc8c',
    'antenna': '#3498db',
    'terrain': '#7f8c8d',
}

# Standard 3-sector azimuth offsets (relative to first sector)
DEFAULT_SECTOR_OFFSETS = [0, 120, 240]

# ─────────────────────────────────────────────────────────────
# GEOMETRY HELPERS
# ─────────────────────────────────────────────────────────────

def destination_point(lat, lon, bearing_deg, distance_m):
    lat_r = lat * D2R
    lon_r = lon * D2R
    b_r   = bearing_deg * D2R
    d_r   = distance_m / EARTH_RADIUS
    lat2  = math.asin(
        math.sin(lat_r) * math.cos(d_r) +
        math.cos(lat_r) * math.sin(d_r) * math.cos(b_r)
    )
    lon2  = lon_r + math.atan2(
        math.sin(b_r) * math.sin(d_r) * math.cos(lat_r),
        math.cos(d_r) - math.sin(lat_r) * math.sin(lat2)
    )
    return lat2 * R2D, lon2 * R2D


def sector_polygon(lat, lon, azimuth, distance_m, h_bw=65, n_pts=40):
    half = h_bw / 2.0
    pts_lat = [lat]
    pts_lon = [lon]
    for off in np.linspace(-half, half, n_pts):
        la, lo = destination_point(lat, lon, (azimuth + off) % 360, distance_m)
        pts_lat.append(la)
        pts_lon.append(lo)
    pts_lat.append(lat)
    pts_lon.append(lon)
    return pts_lat, pts_lon


def hex_to_rgba(hex_color, alpha=0.3):
    h = hex_color.lstrip('#')
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f'rgba({r},{g},{b},{alpha})'


def parse_coord(val):
    if val is None:
        return None
    try:
        return float(str(val).strip())
    except (ValueError, TypeError):
        return None


def get_subsectors(azimuth, tipo):
    """
    Returns list of (azimuth_offset, h_bw) for special antenna types.
    MM  → 4 sub-sectores: ±10° y ±30°, h_bw=15° cada uno
    SAO → 2 sub-sectores: ±20°, h_bw=33° cada uno
    Otherwise → single sector with given h_bw (handled outside)
    """
    az = float(azimuth)
    if tipo and str(tipo).strip().upper() == 'MM':
        return [
            ((az - 30) % 360, 15),
            ((az - 10) % 360, 15),
            ((az + 10) % 360, 15),
            ((az + 30) % 360, 15),
        ]
    elif tipo and str(tipo).strip().upper() == 'SAO':
        return [
            ((az - 20) % 360, 33),
            ((az + 20) % 360, 33),
        ]
    else:
        return None   # normal


# ─────────────────────────────────────────────────────────────
# ELEVATION / TERRAIN
# ─────────────────────────────────────────────────────────────

def get_site_elevation(lat, lon, dataset='srtm90m'):
    try:
        url = f"https://api.opentopodata.org/v1/{dataset}?locations={lat:.8f},{lon:.8f}"
        r = requests.get(url, timeout=15)
        if r.status_code == 200:
            val = r.json()['results'][0]['elevation']
            return float(val) if val is not None else 0.0
    except Exception:
        pass
    return 0.0


def get_terrain_profile(lat, lon, azimuth, total_m, n_samples, dataset='srtm90m'):
    distances = np.linspace(0, total_m, n_samples)
    lats, lons = [], []
    for d in distances:
        la, lo = destination_point(lat, lon, azimuth, float(d))
        lats.append(la)
        lons.append(lo)

    elevations = []
    batch_size = 100
    for start in range(0, n_samples, batch_size):
        bl = lats[start:start + batch_size]
        bo = lons[start:start + batch_size]
        locs = '|'.join([f"{la:.8f},{lo:.8f}" for la, lo in zip(bl, bo)])
        url = f"https://api.opentopodata.org/v1/{dataset}?locations={locs}"
        try:
            r = requests.get(url, timeout=30)
            if r.status_code == 200:
                for p in r.json()['results']:
                    elevations.append(float(p['elevation']) if p['elevation'] is not None else 0.0)
            else:
                elevations.extend([0.0] * len(bl))
        except Exception:
            elevations.extend([0.0] * len(bl))

    return distances, lats, lons, elevations


# ─────────────────────────────────────────────────────────────
# LOBE CALCULATIONS
# ─────────────────────────────────────────────────────────────

def lobe_theoretical_distances(tilt_deg, height_agl_m, vbeam_deg):
    half = vbeam_deg / 2.0
    result = {}
    for name, offset in [('upper', -half), ('central', 0.0), ('lower', half)]:
        angle_rad = (tilt_deg + offset) * D2R
        if angle_rad > 1e-6:
            result[name] = height_agl_m / math.tan(angle_rad)
        else:
            result[name] = float('inf')
    return result


def beam_ground_intersections(distances, elevations, site_elev_m,
                               ant_agl_m, tilt_deg, vbeam_deg):
    ant_abs = site_elev_m + ant_agl_m
    half    = vbeam_deg / 2.0
    result  = {}

    for name, offset in [('upper', -half), ('central', 0.0), ('lower', half)]:
        angle_rad = (tilt_deg + offset) * D2R
        found_d = found_e = None

        for d, elev in zip(distances, elevations):
            if d == 0:
                continue
            beam_h = ant_abs - d * math.tan(angle_rad)
            if elev >= beam_h:
                found_d = d
                found_e = elev
                break

        if found_d is None:
            if angle_rad > 1e-6:
                last_e = elevations[-1] if elevations else site_elev_m
                found_d = (ant_abs - last_e) / math.tan(angle_rad)
            else:
                found_d = float(distances[-1])
            found_e = elevations[-1] if elevations else site_elev_m

        result[name] = (found_d, found_e)

    return result


# ─────────────────────────────────────────────────────────────
# CSV PARSER
# ─────────────────────────────────────────────────────────────

REQUIRED_COLS = {
    'site', 'cell_name', 'azimuth', 'altura', 'h_beamwidth',
    'v_beamwidth', 'tilt_mecanico', 'tilt_electrico', 'radio',
    'latitude', 'longitude', 'Tipo'
}

def parse_csv(content_string):
    """Parse base64-encoded CSV, return (records_dict_by_site, error_str)."""
    try:
        _, content = content_string.split(',', 1)
        decoded = base64.b64decode(content).decode('utf-8', errors='replace')
    except Exception as e:
        return None, f"Error decodificando archivo: {e}"

    try:
        reader = csv.DictReader(io.StringIO(decoded))
        # Normalize header names (strip whitespace)
        rows = []
        for row in reader:
            rows.append({k.strip(): v.strip() for k, v in row.items()})
    except Exception as e:
        return None, f"Error leyendo CSV: {e}"

    if not rows:
        return None, "El CSV no tiene filas de datos."

    # Check columns (case-sensitive as specified, but also try lowercase fallback)
    headers = set(rows[0].keys())
    missing = REQUIRED_COLS - headers
    if missing:
        # Try case-insensitive match
        lower_map = {k.lower(): k for k in headers}
        still_missing = []
        for col in missing:
            if col.lower() in lower_map:
                # remap
                for row in rows:
                    row[col] = row.pop(lower_map[col.lower()], '')
            else:
                still_missing.append(col)
        if still_missing:
            return None, f"Columnas faltantes: {', '.join(still_missing)}"

    # Group by site
    sites = {}
    for row in rows:
        site = row.get('site', '').strip()
        if site not in sites:
            sites[site] = []
        sites[site].append(row)

    return sites, None


# ─────────────────────────────────────────────────────────────
# KML EXPORT
# ─────────────────────────────────────────────────────────────

def generate_kmz_all_sectors(store):
    """
    Generate a KMZ (zipped KML) with ALL sectors and all intersection points.
    """
    import zipfile
    import io as _io

    lat       = store.get('lat', 0)
    lon       = store.get('lon', 0)
    site_name = store.get('site', 'Sitio') or 'Sitio'
    site_elev = store.get('site_elev', 0)
    sectors   = store.get('sectors', [])
    ts        = datetime.now().strftime('%Y%m%d_%H%M%S')

    LOBE_KML_COLOR = {'upper': 'ff0000e7', 'central': 'ff00a5f3', 'lower': 'ff00bc8c'}
    LOBE_LABEL     = {'upper': 'Superior',  'central': 'Central',  'lower': 'Inferior'}

    placemarks = []

    # Site marker
    placemarks.append(f"""  <Placemark>
    <n>{site_name} — Antena</n>
    <description>Lat:{lat:.8f} Lon:{lon:.8f} Elev:{site_elev:.1f}m MSL</description>
    <Style><IconStyle><color>ffffffff</color><scale>1.5</scale>
      <Icon><href>http://maps.google.com/mapfiles/kml/shapes/antenna.png</href></Icon>
    </IconStyle></Style>
    <Point><coordinates>{lon:.8f},{lat:.8f},{site_elev:.1f}</coordinates></Point>
  </Placemark>""")

    for idx, sec in enumerate(sectors):
        if not sec:
            continue
        az    = float(sec.get('azimuth', 0))
        hbw   = float(sec.get('h_beamwidth', 65))
        cell  = sec.get('cell_name', f'S{idx+1}')
        ints  = sec.get('ints', {})

        # Lobe polygons sized to real intersection distance
        for lname in ['upper', 'central', 'lower']:
            lc     = LOBE_KML_COLOR[lname]
            ll     = LOBE_LABEL[lname]
            if not ints.get(lname):
                continue
            int_d, int_e = ints[lname][0], ints[lname][1]
            if int_d <= 0:
                continue
            p_lats, p_lons = sector_polygon(lat, lon, az, int_d, hbw)
            coords = ' '.join([f"{lo:.8f},{la:.8f},0" for la, lo in zip(p_lats, p_lons)])
            placemarks.append(f"""  <Placemark>
    <n>{cell} — {ll} ({int_d:.0f}m)</n>
    <description>Sector:{cell}&#10;Lobulo:{ll}&#10;Dist.real:{int_d:.0f}m&#10;Az:{az:.1f}° HBW:{hbw:.0f}°</description>
    <Style>
      <LineStyle><color>{lc}</color><width>2</width></LineStyle>
      <PolyStyle><color>33{lc[2:]}</color></PolyStyle>
    </Style>
    <Polygon><outerBoundaryIs><LinearRing>
      <coordinates>{coords}</coordinates>
    </LinearRing></outerBoundaryIs></Polygon>
  </Placemark>""")

        # Intersection point markers
        for lname in ['upper', 'central', 'lower']:
            lc    = LOBE_KML_COLOR[lname]
            ll    = LOBE_LABEL[lname]
            if not ints.get(lname):
                continue
            int_d, int_e = ints[lname][0], ints[lname][1]
            if int_d <= 0:
                continue
            il, io = destination_point(lat, lon, az, int_d)
            placemarks.append(f"""  <Placemark>
    <n>{cell} Int.{ll} {int_d:.0f}m</n>
    <description>Sector:{cell}&#10;Interseccion {ll}&#10;Distancia:{int_d:.0f}m&#10;Elevacion:{int_e:.1f}m MSL&#10;Azimut:{az:.1f}°</description>
    <Style><IconStyle><color>{lc}</color><scale>0.85</scale>
      <Icon><href>http://maps.google.com/mapfiles/kml/paddle/wht-circle.png</href></Icon>
    </IconStyle></Style>
    <Point><coordinates>{io:.8f},{il:.8f},{int_e:.1f}</coordinates></Point>
  </Placemark>""")

    kml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
<Document>
  <n>{site_name} Coverage {ts}</n>
  <description>LTE-5G Terrain Generator v3 | by Gustavo Munoz</description>
{''.join(placemarks)}
</Document>
</kml>"""

    kmz_buf = _io.BytesIO()
    with zipfile.ZipFile(kmz_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('doc.kml', kml_str.encode('utf-8'))
    kmz_buf.seek(0)
    return kmz_buf.read()


# ─────────────────────────────────────────────────────────────
# MATPLOTLIB CHART RENDERERS FOR PDF
# ─────────────────────────────────────────────────────────────

def _sector_profile_png(sec, site_elev, width_px=1400, height_px=420, dpi=150):
    """
    Render terrain profile + beam rays for one sector using matplotlib.
    Returns PNG bytes or None on failure.
    """
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import matplotlib.patches as mpatches
        import io as _io
        import numpy as _np

        ints  = sec.get('ints', {})
        az    = float(sec.get('azimuth', 0))
        alt   = float(sec.get('altura', 45))
        vbw   = float(sec.get('v_beamwidth', 7))
        tilt  = float(sec.get('tilt', 0))
        cell  = sec.get('cell_name', '')
        # Stored terrain profile (distances + elevations stored per-sector)
        prof_d = sec.get('profile_distances', [])
        prof_e = sec.get('profile_elevations', [])

        if not prof_d or not prof_e:
            return None

        distances  = list(prof_d)
        elevations = list(prof_e)
        ant_abs    = site_elev + alt

        LOBE_C = {'upper': '#e74c3c', 'central': '#f39c12', 'lower': '#00bc8c'}
        LOBE_L = {'upper': 'Superior', 'central': 'Central', 'lower': 'Inferior'}

        fig, ax = plt.subplots(figsize=(width_px/dpi, height_px/dpi), dpi=dpi)
        fig.patch.set_facecolor('#0d0d0d')
        ax.set_facecolor('#0f1419')

        # Terrain fill
        ax.fill_between(distances, min(elevations)-20, elevations,
                        color='#5a6450', alpha=0.7, zorder=1)
        ax.plot(distances, elevations, color='#a5b08a', linewidth=1.2, zorder=2)

        # Beam rays
        for lname in ['upper', 'central', 'lower']:
            lc       = LOBE_C[lname]
            off      = {'upper': -vbw/2, 'central': 0.0, 'lower': vbw/2}[lname]
            angle    = (tilt + off) * D2R
            int_d    = ints.get(lname, [0, 0])[0] if ints.get(lname) else distances[-1]
            # Build ray
            rx = [0.0]
            ry = [ant_abs]
            for d in distances:
                if d <= 0: continue
                if d >= int_d: break
                rx.append(float(d))
                ry.append(ant_abs - d * math.tan(angle))
            rx.append(float(int_d))
            ry.append(ant_abs - int_d * math.tan(angle))
            lw = 1.8 if lname == 'central' else 1.2
            ax.plot(rx, ry, color=lc, linewidth=lw, linestyle='--',
                    label=LOBE_L[lname], zorder=4)
            # Intersection marker
            int_e = ints[lname][1] if ints.get(lname) else elevations[-1]
            ax.plot(int_d, int_e, 'x', color=lc, markersize=8, markeredgewidth=2, zorder=5)
            ax.annotate(f"{int_d:.0f}m",
                        xy=(int_d, int_e), xytext=(4, 6),
                        textcoords='offset points',
                        fontsize=6, color=lc)

        # Antenna marker
        ax.plot([0], [ant_abs], '^', color='#3498db', markersize=8, zorder=6, label='Antena')
        ax.annotate(f"{ant_abs:.0f}m MSL",
                    xy=(0, ant_abs), xytext=(8, 0),
                    textcoords='offset points',
                    fontsize=6, color='#3498db')
        ax.vlines(0, site_elev, ant_abs, colors='#3498db', linewidth=2, zorder=5)

        # Axes
        all_y = list(elevations) + [ant_abs]
        all_int_d = [ints[ln][0] for ln in ints if ints[ln]]
        x_max = max(distances + all_int_d) * 1.04 if all_int_d else max(distances) * 1.04
        y_lo = min(all_y); y_hi = max(all_y)
        y_pad = max((y_hi - y_lo) * 0.15, alt * 0.5, 20)
        ax.set_xlim(0, x_max)
        ax.set_ylim(y_lo - y_pad, y_hi + y_pad)
        ax.set_xlabel('Distancia (m)', color='#aaa', fontsize=8)
        ax.set_ylabel('Elev (m MSL)', color='#aaa', fontsize=8)
        ax.tick_params(colors='#888', labelsize=7)
        for sp in ax.spines.values(): sp.set_color('#333')
        ax.grid(color='#222', linewidth=0.5, alpha=0.6)
        ax.set_title(f"{cell}  Az:{az:.0f}°  Tilt:{tilt:.1f}°  AGL:{alt:.0f}m",
                     color='#ccc', fontsize=8, loc='left', pad=4)
        ax.legend(fontsize=7, facecolor='#1a1a2e', edgecolor='#333',
                  labelcolor='#ccc', loc='upper right')

        buf = _io.BytesIO()
        fig.tight_layout(pad=0.5)
        fig.savefig(buf, format='png', dpi=dpi, facecolor=fig.get_facecolor())
        plt.close(fig)
        buf.seek(0)
        return buf.read()
    except Exception as e:
        import traceback; traceback.print_exc()
        return None


def _map_overview_png(store, width_px=1400, height_px=500, dpi=150):
    """
    Render a top-down azimuth diagram (compass rose + sector fans) using matplotlib.
    Note: cannot render satellite tiles server-side; draws a schematic instead.
    """
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import matplotlib.patches as mpatches
        from matplotlib.patches import Wedge
        import io as _io

        sectors   = store.get('sectors', [])
        site_name = store.get('site', '') or ''
        lat       = store.get('lat', 0)
        lon       = store.get('lon', 0)
        site_elev = store.get('site_elev', 0)

        fig, ax = plt.subplots(figsize=(width_px/dpi, height_px/dpi), dpi=dpi)
        fig.patch.set_facecolor('#0d0d0d')
        ax.set_facecolor('#0f1419')
        ax.set_aspect('equal')
        ax.axis('off')

        # Draw compass ticks
        for deg in range(0, 360, 30):
            rad = math.radians(90 - deg)   # convert bearing to math angle
            ax.plot([0, 0.95*math.cos(rad)], [0, 0.95*math.sin(rad)],
                    color='#222', linewidth=0.5)
            ax.text(1.05*math.cos(rad), 1.05*math.sin(rad),
                    f'{deg}°', color='#555', ha='center', va='center', fontsize=6)

        # N/E/S/W labels
        for label, deg in [('N',0),('E',90),('S',180),('W',270)]:
            rad = math.radians(90 - deg)
            ax.text(1.18*math.cos(rad), 1.18*math.sin(rad),
                    label, color='#888', ha='center', va='center',
                    fontsize=9, fontweight='bold')

        # Outer circle
        circle = plt.Circle((0,0), 1.0, fill=False, color='#333', linewidth=1)
        ax.add_patch(circle)

        colors = ['#3498db', '#e74c3c', '#2ecc71']
        for idx, sec in enumerate(sectors):
            if not sec or not sec.get('cell_name'):
                continue
            az   = float(sec.get('azimuth', 0))
            hbw  = float(sec.get('h_beamwidth', 65))
            cell = sec.get('cell_name', '')
            ints = sec.get('ints', {})
            col  = colors[idx % len(colors)]

            # Normalise central distance for display
            d_cen = ints.get('central', [0])[0] if ints.get('central') else 0
            d_sup = ints.get('upper',   [0])[0] if ints.get('upper')   else 0
            d_inf = ints.get('lower',   [0])[0] if ints.get('lower')   else 0
            max_d = max(d_cen, d_sup, d_inf, 1)

            for lname, lc, alpha in [
                ('upper',   '#e74c3c', 0.12),
                ('central', col,       0.25),
                ('lower',   '#00bc8c', 0.12),
            ]:
                d = ints.get(lname, [0])[0] if ints.get(lname) else 0
                r = min(d / max_d * 0.85, 0.90) if max_d > 0 else 0.5
                # Matplotlib Wedge: angle measured from x-axis CCW; bearing from N CW
                # bearing az → math angle: 90 - az
                theta1 = 90 - (az + hbw/2)
                theta2 = 90 - (az - hbw/2)
                w = Wedge((0,0), r, theta1, theta2,
                          facecolor=lc, alpha=alpha, edgecolor=lc, linewidth=0.8)
                ax.add_patch(w)

            # Intersection point markers at each lobe tip
            for lname, lc in [('upper','#e74c3c'),('central',col),('lower','#00bc8c')]:
                d = ints.get(lname, [0])[0] if ints.get(lname) else 0
                r = min(d / max_d * 0.85, 0.90) if max_d > 0 else 0.5
                rad = math.radians(90 - az)
                ax.plot(r*math.cos(rad), r*math.sin(rad), 'o',
                        color=lc, markersize=4, zorder=6)

            # Label at central lobe tip
            r_lab = min(d_cen / max_d * 0.85, 0.90) * 1.05 if max_d > 0 else 0.55
            rad_az = math.radians(90 - az)
            ax.text(r_lab*math.cos(rad_az), r_lab*math.sin(rad_az),
                    f" {cell}\n Az:{az:.0f}°",
                    color=col, fontsize=6, ha='center', va='center',
                    bbox=dict(facecolor='#0d0d0d', edgecolor='none', alpha=0.6, pad=1))

        # Site dot
        ax.plot(0, 0, '*', color='white', markersize=12, zorder=10)
        ax.set_title(
            f"Sitio: {site_name}  |  {lat:.6f}, {lon:.6f}  |  Elev: {site_elev:.1f}m MSL | Diagrama esquematico de sectores",
            color="#aaa", fontsize=7, loc="center", pad=6)



        ax.set_xlim(-1.35, 1.35)
        ax.set_ylim(-1.35, 1.35)

        buf = _io.BytesIO()
        fig.tight_layout(pad=0.3)
        fig.savefig(buf, format='png', dpi=dpi, facecolor=fig.get_facecolor())
        plt.close(fig)
        buf.seek(0)
        return buf.read()
    except Exception as e:
        import traceback; traceback.print_exc()
        return None


# ─────────────────────────────────────────────────────────────
# PDF REPORT
# ─────────────────────────────────────────────────────────────

def generate_pdf_report(store):
    """Generate a data-only PDF report from the analysis store — no image capture needed."""
    from reportlab.platypus import PageBreak
    import io as _io

    buf = _io.BytesIO()
    PW, PH = landscape(A4)
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4),
        leftMargin=1.8*cm, rightMargin=1.8*cm,
        topMargin=1.5*cm, bottomMargin=1.5*cm
    )

    BLU  = rl_colors.HexColor('#2980b9')
    GRN  = rl_colors.HexColor('#16a085')
    DARK = rl_colors.HexColor('#1a252f')
    MID  = rl_colors.HexColor('#bdc3c7')
    RED  = rl_colors.HexColor('#c0392b')
    ORG  = rl_colors.HexColor('#d35400')
    TEAL = rl_colors.HexColor('#16a085')

    h1    = ParagraphStyle('h1',    fontSize=16, fontName='Helvetica-Bold', textColor=BLU,  spaceAfter=4, leading=20)
    h2    = ParagraphStyle('h2',    fontSize=10, fontName='Helvetica-Bold', textColor=GRN,  spaceAfter=3, spaceBefore=8)
    h3    = ParagraphStyle('h3',    fontSize=8,  fontName='Helvetica-Bold', textColor=DARK, spaceAfter=2, spaceBefore=4)
    small = ParagraphStyle('small', fontSize=7,  fontName='Helvetica',      textColor=rl_colors.HexColor('#7f8c8d'), leading=9)
    note  = ParagraphStyle('note',  fontSize=7,  fontName='Helvetica-Oblique', textColor=rl_colors.HexColor('#95a5a6'), leading=9)

    def hr():      return HRFlowable(width='100%', thickness=0.5, color=MID,  spaceAfter=4, spaceBefore=4)
    def hr_blue(): return HRFlowable(width='100%', thickness=1.5, color=BLU,  spaceAfter=6, spaceBefore=2)

    def styled_table(data, col_widths, header_color=DARK):
        t = Table(data, colWidths=col_widths)
        style_cmds = [
            ('BACKGROUND',    (0,0),  (-1,0),  header_color),
            ('TEXTCOLOR',     (0,0),  (-1,0),  rl_colors.white),
            ('FONTNAME',      (0,0),  (-1,0),  'Helvetica-Bold'),
            ('FONTSIZE',      (0,0),  (-1,-1), 7.5),
            ('FONTNAME',      (0,1),  (-1,-1), 'Helvetica'),
            ('GRID',          (0,0),  (-1,-1), 0.35, MID),
            ('LEFTPADDING',   (0,0),  (-1,-1), 5),
            ('RIGHTPADDING',  (0,0),  (-1,-1), 5),
            ('TOPPADDING',    (0,0),  (-1,-1), 3),
            ('BOTTOMPADDING', (0,0),  (-1,-1), 3),
            ('VALIGN',        (0,0),  (-1,-1), 'MIDDLE'),
        ]
        for i in range(1, len(data)):
            bg = rl_colors.HexColor('#f5f8fa') if i % 2 == 0 else rl_colors.white
            style_cmds.append(('BACKGROUND', (0,i), (-1,i), bg))
        t.setStyle(TableStyle(style_cmds))
        return t

    def fmt_d(v):
        try:
            fv = float(v)
            if fv < 0 or fv > 1e8: return 'infinito'
            return f"{fv:.0f} m"
        except: return str(v) if v is not None else '—'

    sectors   = store.get('sectors', [])
    lat       = store.get('lat', 0)
    lon       = store.get('lon', 0)
    site_name = store.get('site', '—') or '—'
    site_elev = store.get('site_elev', 0)
    dataset   = store.get('dataset', 'srtm90m')
    ts        = datetime.now().strftime('%Y-%m-%d  %H:%M:%S')

    story = []

    # ── Cover ──
    story.append(Paragraph('LTE-5G Antenna Coverage Report', h1))
    story.append(Paragraph(
        f'Sitio: <b>{site_name}</b>  |  Lat: {lat:.8f}  Lon: {lon:.8f}  |  '
        f'Elev. sitio: {site_elev:.1f} m MSL  |  Dataset: {dataset}  |  {ts}', small))
    story.append(hr_blue())
    story.append(Spacer(1, 4))

    # ── Per-sector tables ──
    LOBE_LABEL = {'upper': 'Superior', 'central': 'Central', 'lower': 'Inferior'}

    for idx, sec in enumerate(sectors, 1):
        if not sec:
            continue
        cell  = sec.get('cell_name', f'Sector {idx}')
        az    = sec.get('azimuth', 0)
        radio = sec.get('radio', '—')
        tipo  = sec.get('tipo', 'NORMAL')
        alt   = sec.get('altura', 0)
        hbw   = sec.get('h_beamwidth', 65)
        vbw   = sec.get('v_beamwidth', 7)
        tmec  = float(sec.get('tilt_mecanico', 0) or 0)
        telec = float(sec.get('tilt_electrico', 0) or 0)
        tilt  = float(sec.get('tilt', 0) or 0)
        if tilt == 0: tilt = tmec + telec  # fallback if tilt not stored
        ints  = sec.get('ints', {})
        lobes = sec.get('lobes', {})

        story.append(Paragraph(f'SECTOR {idx} — {cell}  |  Az: {az:.1f}°  |  Radio: {radio}  |  Tipo: {tipo}', h2))

        CW6 = [3.5*cm, 3.2*cm, 3.5*cm, 3.2*cm, 3.5*cm, 3.2*cm]
        data_params = [
            ['Parametro', 'Valor', 'Parametro', 'Valor', 'Parametro', 'Valor'],
            ['Azimut',       f"{az:.1f}°",     'Altura AGL',    f"{alt:.0f} m",       'Elev. sitio',    f"{site_elev:.1f} m MSL"],
            ['Tilt Mec.',    f"{tmec:.1f}°",   'Tilt Elec.',    f"{telec:.1f}°",      'Tilt Total',     f"{tilt:.1f}°"],
            ['H-Beamwidth',  f"{hbw:.0f}°",    'V-Beamwidth',   f"{vbw:.1f}°",        'Radio',          radio],
        ]
        story.append(styled_table(data_params, CW6))
        story.append(Spacer(1, 4))

        # Intersection table
        CW5 = [3.5*cm, 3.5*cm, 3.5*cm, 3.5*cm, 3.5*cm]
        data_ints = [['Lobulo', 'Dist. Teorica', 'Dist. Real (intersec.)', 'Elev. intersec. MSL', 'Diferencia']]
        for lname in ['upper', 'central', 'lower']:
            ll    = LOBE_LABEL[lname]
            d_teo = lobes.get(lname, -1)
            d_real, e_real = (ints[lname][0], ints[lname][1]) if ints.get(lname) else (0, 0)
            try:
                diff  = float(d_real) - float(d_teo) if d_teo and d_teo > 0 else 0
                diffs = f"+{diff:.0f} m" if diff >= 0 else f"{diff:.0f} m"
            except: diffs = '—'
            data_ints.append([ll, fmt_d(d_teo), fmt_d(d_real), f"{float(e_real):.1f} m MSL" if e_real else '—', diffs])
        story.append(styled_table(data_ints, CW5))
        story.append(Spacer(1, 8))

    # ── Page 2: Charts ──────────────────────────────────────────
    from reportlab.platypus import PageBreak, Image as RLImage
    import io as _io2

    def embed_mpl(png_bytes, title, w=PW-3.6*cm, h=7*cm):
        if not png_bytes:
            return [Paragraph(f'— {title}: no disponible —', note), Spacer(1,4)]
        try:
            img = RLImage(_io2.BytesIO(png_bytes), width=w, height=h)
            return [Paragraph(title, h3), img, Spacer(1,6)]
        except Exception as ex:
            return [Paragraph(f'— {title}: error ({ex}) —', note), Spacer(1,4)]

    story.append(PageBreak())
    story.append(Paragraph('GRAFICAS DEL ANALISIS', h2))
    story.append(hr_blue())

    # Map overview schematic
    map_png = _map_overview_png(store, width_px=1400, height_px=460, dpi=140)
    story += embed_mpl(map_png, 'Vista de Sectores — Diagrama de Azimuts y Distancias Reales',
                       h=8*cm)

    # One terrain profile per sector
    for idx, sec in enumerate(sectors, 1):
        if not sec or not sec.get('cell_name'):
            continue
        cell = sec.get('cell_name', f'S{idx}')
        az   = sec.get('azimuth', 0)
        png  = _sector_profile_png(sec, site_elev, width_px=1400, height_px=400, dpi=140)
        story += embed_mpl(png,
            f'Perfil de Relieve — S{idx}: {cell}  Az:{az:.0f}°',
            h=6*cm)

    story.append(hr())
    story.append(Paragraph(
        f'Datos de elevacion: api.opentopodata.org  |  Dataset: {dataset}  |  '
        'LTE-5G Terrain Generator v3  |  by Gustavo Munoz', note))

    def draw_wm(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica-Oblique', 8)
        canvas.setFillColor(BLU)
        canvas.setFillAlpha(0.75)
        canvas.drawString(doc.leftMargin, PH - doc.topMargin + 6, 'by Gustavo Munoz')
        canvas.restoreState()

    doc.build(story, onFirstPage=draw_wm, onLaterPages=draw_wm)
    buf.seek(0)
    return buf.read()


# ─────────────────────────────────────────────────────────────
# STYLES
# ─────────────────────────────────────────────────────────────
LABEL_S  = {'fontSize': '0.75rem', 'color': '#adb5bd', 'marginBottom': '2px'}
INPUT_S  = {'fontSize': '0.82rem', 'backgroundColor': '#1a1a2e',
            'color': '#e0e0e0', 'border': '1px solid #444', 'borderRadius': '4px'}
SEC_HEAD = {'fontSize': '0.68rem', 'fontWeight': '700', 'letterSpacing': '1.2px',
            'color': '#3498db', 'textTransform': 'uppercase',
            'marginBottom': '5px', 'marginTop': '8px'}


def lbl(label, component):
    return html.Div([html.Div(label, style=LABEL_S), component], className="mb-2")


def sector_input_group(idx, color):
    """Build input block for one sector (1-indexed)."""
    i = str(idx)
    c_style = {**INPUT_S, 'borderLeft': f'3px solid {color}'}
    return html.Div([
        html.Div(f"SECTOR {idx}", style={**SEC_HEAD, 'color': color}),
        lbl(f"Cell Name",
            dbc.Input(id=f's{i}-cell-name', type='text', placeholder='Cell Name',
                      style=c_style)),
        dbc.Row([
            dbc.Col(lbl("Azimut (°)",
                dbc.Input(id=f's{i}-azimuth', type='number', value=0 if idx==1 else (120*(idx-1)),
                          min=0, max=360, step=0.1, style=c_style)), width=6),
            dbc.Col(lbl("Radio",
                dbc.Input(id=f's{i}-radio', type='text', placeholder='LTE/NR',
                          style=c_style)), width=6),
        ], className="g-1"),
        dbc.Row([
            dbc.Col(lbl("Altura AGL (m)",
                dbc.Input(id=f's{i}-altura', type='number', value=45,
                          min=1, max=500, step=0.5, style=c_style)), width=6),
            dbc.Col(lbl("Tipo",
                dbc.Select(id=f's{i}-tipo',
                    options=[
                        {'label': 'Normal', 'value': 'NORMAL'},
                        {'label': 'MM (4 sub)', 'value': 'MM'},
                        {'label': 'SAO (2 sub)', 'value': 'SAO'},
                    ],
                    value='NORMAL', style=c_style)), width=6),
        ], className="g-1"),
        dbc.Row([
            dbc.Col(lbl("H-Beam (°)",
                dbc.Input(id=f's{i}-hbw', type='number', value=65,
                          min=5, max=120, step=5, style=c_style)), width=6),
            dbc.Col(lbl("V-Beam (°)",
                dbc.Input(id=f's{i}-vbw', type='number', value=7,
                          min=1, max=30, step=0.5, style=c_style)), width=6),
        ], className="g-1"),
        dbc.Row([
            dbc.Col(lbl("Tilt Mec. (°)",
                dbc.Input(id=f's{i}-tilt-mec', type='number', value=6,
                          min=0, max=20, step=0.1, style=c_style)), width=6),
            dbc.Col(lbl("Tilt Elec. (°)",
                dbc.Input(id=f's{i}-tilt-elec', type='number', value=3,
                          min=0, max=20, step=0.1, style=c_style)), width=6),
        ], className="g-1"),
    ], style={'padding': '6px', 'marginBottom': '6px',
              'border': f'1px solid {color}33', 'borderRadius': '5px',
              'backgroundColor': '#0f0f1a'})


# ─────────────────────────────────────────────────────────────
# LAYOUT
# ─────────────────────────────────────────────────────────────

app.layout = dbc.Container([

    # ── Header ──────────────────────────────────────────────
    dbc.Row([
        dbc.Col(html.Div([
            html.Div("by Gustavo Muñoz",
                     style={'fontSize': '0.65rem', 'color': '#3498db', 'fontStyle': 'italic',
                            'fontWeight': '600', 'opacity': '0.80', 'lineHeight': '1',
                            'marginBottom': '1px'}),
            html.Div([
                html.Span([html.I(className="fas fa-broadcast-tower me-2",
                                  style={'color': '#3498db'}),
                           "LTE-5G  KML + Terrain Generator  v3"],
                          style={'fontSize': '1.1rem', 'fontWeight': '700', 'color': '#e0e0e0'}),
                html.Span("  Multi-Sector · CSV Import · MM / SAO Support",
                          style={'fontSize': '0.78rem', 'color': '#666'}),
            ]),
        ], className="py-2"), width=True),
        dbc.Col(html.Div([
            html.A(
                [html.I(className="fas fa-file-csv me-1"),
                 " Download Template"],
                href="/download-template",
                target="_blank",
                style={
                    'fontSize': '0.75rem', 'color': '#2ecc71',
                    'textDecoration': 'none',
                    'border': '1px solid #2ecc7155',
                    'borderRadius': '4px',
                    'padding': '3px 10px',
                    'backgroundColor': '#0d1f14',
                    'whiteSpace': 'nowrap',
                    'fontWeight': '600',
                    'letterSpacing': '0.3px',
                }
            )
        ], className="py-2 d-flex align-items-center justify-content-end"), width='auto'),
    ],
    style={'borderBottom': '1px solid #2a2a2a', 'marginBottom': '8px'}),

    # ── Main layout ─────────────────────────────────────────
    dbc.Row([

        # ════ LEFT SIDEBAR ════════════════════════════════
        dbc.Col([
            # CSV Upload
            html.Div("IMPORTAR CSV", style=SEC_HEAD),
            dcc.Upload(
                id='csv-upload',
                children=html.Div([
                    html.I(className="fas fa-file-csv me-2", style={'color': '#2ecc71'}),
                    "Arrastrar CSV o ",
                    html.A("clic para seleccionar", style={'color': '#3498db'})
                ]),
                style={
                    'width': '100%', 'lineHeight': '36px', 'borderWidth': '1px',
                    'borderStyle': 'dashed', 'borderRadius': '5px', 'textAlign': 'center',
                    'backgroundColor': '#0f0f1a', 'borderColor': '#2ecc71',
                    'fontSize': '0.75rem', 'color': '#aaa', 'cursor': 'pointer',
                    'marginBottom': '5px'
                },
                multiple=False
            ),
            html.Div(id='csv-status', style={'fontSize': '0.7rem', 'marginBottom': '4px'}),

            # Site selector
            lbl("Seleccionar Sitio",
                dbc.Select(id='site-select',
                    options=[],
                    placeholder='— Cargar CSV primero —',
                    style=INPUT_S)),

            html.Div(id='site-elev-display',
                     children=html.Small("Elev. sitio: —",
                                         style={'color': '#888', 'fontSize': '0.73rem'}),
                     className="mb-2"),

            html.Hr(style={'borderColor': '#2a2a2a', 'margin': '6px 0'}),

            # Coordinates
            html.Div("GEOLOCALIZACION", style=SEC_HEAD),
            lbl("Latitud",
                dbc.Input(id='lat-input', type='text', value='14.64821000',
                          placeholder='14.64821000',
                          style={**INPUT_S, 'fontFamily': 'monospace'})),
            lbl("Longitud",
                dbc.Input(id='lon-input', type='text', value='-90.58095000',
                          placeholder='-90.58095000',
                          style={**INPUT_S, 'fontFamily': 'monospace'})),

            html.Hr(style={'borderColor': '#2a2a2a', 'margin': '6px 0'}),

            # Terrain settings
            html.Div("RELIEVE", style=SEC_HEAD),
            lbl("Dataset elevacion",
                dbc.Select(id='terrain-dataset',
                    options=[
                        {'label': 'SRTM 90m', 'value': 'srtm90m'},
                        {'label': 'SRTM 30m', 'value': 'srtm30m'},
                        {'label': 'ASTER 30m', 'value': 'aster30m'},
                        {'label': 'ETOPO1',   'value': 'etopo1'},
                    ],
                    value='srtm90m', style=INPUT_S)),
            lbl("Muestras",
                dbc.Input(id='terrain-samples', type='number', value=80,
                          min=20, max=300, step=10, style=INPUT_S)),
            lbl("Modo longitud",
                dbc.RadioItems(id='profile-mode',
                    options=[{'label': ' Auto', 'value': 'auto'},
                             {'label': ' Manual', 'value': 'manual'}],
                    value='manual', inline=True,
                    inputStyle={'marginRight': '3px'},
                    labelStyle={'marginRight': '10px', 'fontSize': '0.78rem'})),
            lbl("Longitud manual (m)",
                dbc.Input(id='manual-profile-length', type='number', value=5500,
                          min=200, max=50000, step=100, style=INPUT_S)),

            html.Hr(style={'borderColor': '#2a2a2a', 'margin': '6px 0'}),

            # Buttons
            dbc.Button([html.I(className="fas fa-calculator me-2"), "Generar Análisis"],
                       id='generate-btn', color="info", className="w-100 mb-2", size="sm"),
            dbc.Button([html.I(className="fas fa-download me-2"), "Descargar KMZ"],
                       id='download-kml-btn', color="success", outline=True,
                       className="w-100 mb-2", size="sm"),
            dbc.Button([html.I(className="fas fa-file-pdf me-2"), "Exportar PDF"],
                       id='download-pdf-btn', color="warning", outline=True,
                       className="w-100 mb-2", size="sm"),

            html.Hr(style={'borderColor': '#2a2a2a', 'margin': '6px 0'}),

            # Ruler
            html.Div("REGLA", style=SEC_HEAD),
            dbc.Button([html.I(className="fas fa-ruler me-2"), "Activar Regla"],
                id='ruler-btn', color="secondary", outline=True,
                className="w-100 mb-1", size="sm"),
            html.Div(id='ruler-result',
                     style={'background': '#1a1a2e', 'borderRadius': '4px',
                            'padding': '5px 7px', 'fontSize': '0.73rem',
                            'border': '1px solid #333', 'minHeight': '40px'}),

            # Hidden stores
            dcc.Download(id="download-kml"),
            dcc.Download(id="download-pdf"),
            dcc.Store(id='csv-store'),           # all site data from CSV
            dcc.Store(id='analysis-store'),
            dcc.Store(id='ruler-store'),
            dcc.Store(id='ruler-map-store'),
            dcc.Store(id='map-figure-store'),
            dcc.Store(id='intersections-store'),
            dcc.Store(id='elevations-store'),
            html.Div(id='status-alert', className="mt-2"),

        ], width=2, style={'paddingRight': '5px', 'overflowY': 'auto', 'maxHeight': '98vh'}),

        # ════ CENTER-LEFT — Sector inputs + Map ════════════
        dbc.Col([
            # Three sector input panels
            html.Div("CONFIGURACION DE SECTORES", style=SEC_HEAD),
            dbc.Row([
                dbc.Col(sector_input_group(1, SECTOR_COLORS[0]), width=4),
                dbc.Col(sector_input_group(2, SECTOR_COLORS[1]), width=4),
                dbc.Col(sector_input_group(3, SECTOR_COLORS[2]), width=4),
            ], className="g-1"),

            # Map
            html.Div("MAPA SATELLITE DE COBERTURA", style={**SEC_HEAD, 'marginTop': '8px'}),
            dcc.Graph(id='coverage-map',
                      style={'height': '42vh', 'borderRadius': '5px'},
                      config={'scrollZoom': True}),

        ], width=7, style={'paddingLeft': '4px', 'paddingRight': '4px',
                            'overflowY': 'auto', 'maxHeight': '98vh'}),

        # ════ RIGHT — Results panel ════════════════════════
        dbc.Col([
            html.Div("RESULTADOS", style=SEC_HEAD),
            html.Div(id='results-cards',
                     style={'fontSize': '0.78rem', 'overflowY': 'auto', 'maxHeight': '92vh'}),
        ], width=3, style={'paddingLeft': '4px', 'overflowY': 'auto', 'maxHeight': '98vh'}),

    ], style={'marginLeft': 0, 'marginRight': 0}),

    # ── Bottom: 3 terrain profile charts ─────────────────────
    dbc.Row([
        dbc.Col([
            html.Div("PERFIL DE RELIEVE — SECTOR 1",
                     style={**SEC_HEAD, 'color': SECTOR_COLORS[0], 'marginTop': '8px'}),
            dcc.Graph(id='terrain-chart-s1',
                      style={'height': '28vh', 'borderRadius': '5px'},
                      config={'displayModeBar': True}),
        ], width=4),
        dbc.Col([
            html.Div("PERFIL DE RELIEVE — SECTOR 2",
                     style={**SEC_HEAD, 'color': SECTOR_COLORS[1], 'marginTop': '8px'}),
            dcc.Graph(id='terrain-chart-s2',
                      style={'height': '28vh', 'borderRadius': '5px'},
                      config={'displayModeBar': True}),
        ], width=4),
        dbc.Col([
            html.Div("PERFIL DE RELIEVE — SECTOR 3",
                     style={**SEC_HEAD, 'color': SECTOR_COLORS[2], 'marginTop': '8px'}),
            dcc.Graph(id='terrain-chart-s3',
                      style={'height': '28vh', 'borderRadius': '5px'},
                      config={'displayModeBar': True}),
        ], width=4),
    ], style={'marginLeft': 0, 'marginRight': 0, 'borderTop': '1px solid #222'}),

    dcc.Loading(id="loading-wrap", type="circle",
                children=html.Div(id="loading-output"),
                style={'position': 'fixed', 'top': '50%', 'left': '50%', 'zIndex': 9999}),

    # ── Modal: campos vacíos ─────────────────────────────────
    dbc.Modal([
        dbc.ModalHeader(dbc.ModalTitle([
            html.I(className="fas fa-exclamation-triangle me-2", style={'color': '#f39c12'}),
            "Campos Requeridos Vacíos"
        ]), style={'backgroundColor': '#1a1a2e', 'borderBottom': '1px solid #333'}),
        dbc.ModalBody(
            html.Div(id='modal-body-text',
                     style={'color': '#e0e0e0', 'fontSize': '0.9rem', 'lineHeight': '1.6'}),
            style={'backgroundColor': '#12121f'}
        ),
        dbc.ModalFooter(
            dbc.Button("Entendido", id="modal-close-btn", color="warning", size="sm"),
            style={'backgroundColor': '#1a1a2e', 'borderTop': '1px solid #333'}
        ),
    ], id="empty-fields-modal", is_open=False,
       centered=True,
       style={'fontFamily': 'monospace'}),

], fluid=True, style={'backgroundColor': '#0d0d0d', 'minHeight': '100vh', 'padding': '0 8px'})



# ─────────────────────────────────────────────────────────────
# AUTO-UPDATE HBW / VBW WHEN TIPO CHANGES
# ─────────────────────────────────────────────────────────────

TIPO_DEFAULTS = {
    'NORMAL': (65, 7),
    'MM':     (15, 5),
    'SAO':    (33, 7),
}

def _make_tipo_callback(sector_idx):
    i = str(sector_idx)
    @app.callback(
        Output(f's{i}-hbw', 'value'),
        Output(f's{i}-vbw', 'value'),
        Input(f's{i}-tipo', 'value'),
        prevent_initial_call=True
    )
    def update_beamwidths(tipo):
        hbw, vbw = TIPO_DEFAULTS.get(str(tipo).strip().upper() if tipo else 'NORMAL', (65, 7))
        return hbw, vbw
    update_beamwidths.__name__ = f'update_beamwidths_s{i}'
    return update_beamwidths

_cb1 = _make_tipo_callback(1)
_cb2 = _make_tipo_callback(2)
_cb3 = _make_tipo_callback(3)

# ─────────────────────────────────────────────────────────────
# CSV PARSE CALLBACK → populate site selector + store
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('csv-store',   'data'),
    Output('site-select', 'options'),
    Output('site-select', 'value'),
    Output('csv-status',  'children'),
    Input('csv-upload',   'contents'),
    State('csv-upload',   'filename'),
    prevent_initial_call=True
)
def load_csv(contents, filename):
    if contents is None:
        return None, [], None, ""

    sites_data, err = parse_csv(contents)
    if err:
        msg = dbc.Alert(err, color="danger", style={'fontSize': '0.7rem', 'padding': '4px 8px'})
        return None, [], None, msg

    options = [{'label': s, 'value': s} for s in sorted(sites_data.keys())]
    first   = options[0]['value'] if options else None
    count   = sum(len(v) for v in sites_data.values())
    msg = dbc.Alert(
        f"✓ {filename}: {count} celdas en {len(sites_data)} sitios",
        color="success", style={'fontSize': '0.7rem', 'padding': '4px 8px'}
    )
    return sites_data, options, first, msg


# ─────────────────────────────────────────────────────────────
# POPULATE SECTOR INPUTS FROM SELECTED SITE
# ─────────────────────────────────────────────────────────────

def _safe(val, default=0.0):
    """Convert to float; return default only if val is None or non-parseable."""
    if val is None: return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default

def _safe_str(val, default=''):
    return str(val).strip() if val else default


@app.callback(
    # Sector 1
    Output('s1-cell-name', 'value'),
    Output('s1-azimuth',   'value'),
    Output('s1-radio',     'value'),
    Output('s1-altura',    'value'),
    Output('s1-tipo',      'value'),
    Output('s1-hbw',       'value', allow_duplicate=True),
    Output('s1-vbw',       'value', allow_duplicate=True),
    Output('s1-tilt-mec',  'value'),
    Output('s1-tilt-elec', 'value'),
    # Sector 2
    Output('s2-cell-name', 'value'),
    Output('s2-azimuth',   'value'),
    Output('s2-radio',     'value'),
    Output('s2-altura',    'value'),
    Output('s2-tipo',      'value'),
    Output('s2-hbw',       'value', allow_duplicate=True),
    Output('s2-vbw',       'value', allow_duplicate=True),
    Output('s2-tilt-mec',  'value'),
    Output('s2-tilt-elec', 'value'),
    # Sector 3
    Output('s3-cell-name', 'value'),
    Output('s3-azimuth',   'value'),
    Output('s3-radio',     'value'),
    Output('s3-altura',    'value'),
    Output('s3-tipo',      'value'),
    Output('s3-hbw',       'value', allow_duplicate=True),
    Output('s3-vbw',       'value', allow_duplicate=True),
    Output('s3-tilt-mec',  'value'),
    Output('s3-tilt-elec', 'value'),
    # Lat/Lon
    Output('lat-input',    'value'),
    Output('lon-input',    'value'),
    Input('site-select',   'value'),
    State('csv-store',     'data'),
    prevent_initial_call=True
)
def populate_sectors(site_name, csv_data):
    BLANK = ('', 0, '', 45, 'NORMAL', 65, 9, 6, 3)
    def blank_row():
        return ('', 0, '', 45, 'NORMAL', 65, 9, 6, 3)
    def row_vals(r):
        tipo_raw = _safe_str(r.get('Tipo', r.get('tipo', 'NORMAL')))
        tipo = tipo_raw.upper() if tipo_raw.upper() in ('MM', 'SAO') else 'NORMAL'
        # Default beamwidths per tipo
        hbw_def, vbw_def = {'NORMAL': (65, 7), 'MM': (15, 5), 'SAO': (33, 7)}.get(tipo, (65, 7))
        return (
            _safe_str(r.get('cell_name', '')),
            _safe(r.get('azimuth', 0)),
            _safe_str(r.get('radio', '')),
            _safe(r.get('altura', 45)),
            tipo,
            _safe(r.get('h_beamwidth', hbw_def)),
            _safe(r.get('v_beamwidth', vbw_def)),
            _safe(r.get('tilt_mecanico', 6)),
            _safe(r.get('tilt_electrico', 3)),
        )

    if not site_name or not csv_data or site_name not in csv_data:
        b = blank_row()
        return (*b, *b, *b, '14.64821000', '-90.58095000')

    rows = csv_data[site_name]
    # Up to 3 sectors
    sectors = rows[:3]
    while len(sectors) < 3:
        sectors.append({})

    v1 = row_vals(sectors[0])
    v2 = row_vals(sectors[1]) if sectors[1] else blank_row()
    v3 = row_vals(sectors[2]) if sectors[2] else blank_row()

    # Coordinates from first sector row
    lat = _safe(rows[0].get('latitude', 14.64821), 14.64821)
    lon = _safe(rows[0].get('longitude', -90.58095), -90.58095)

    return (*v1, *v2, *v3, f"{lat:.8f}", f"{lon:.8f}")


# ─────────────────────────────────────────────────────────────
# MAIN ANALYSIS CALLBACK
# ─────────────────────────────────────────────────────────────

def build_terrain_figure(distances, elevations, site_elev, ant_agl, tilt, vbeam,
                          intersections, color, sector_label):
    """Build a terrain profile figure for one sector.
    X-axis extends to the farthest real beam intersection so the upper lobe
    is always visible even when it lands beyond the terrain profile length.
    """
    fig = go.Figure()
    ant_abs  = site_elev + ant_agl
    elev_arr = list(elevations)
    elev_min = min(elev_arr)
    elev_max = max(elev_arr)
    y_floor  = elev_min - max((elev_max - elev_min) * 0.10, ant_agl * 0.5, 15)

    # X-axis upper bound = max of terrain profile end AND all intersection distances
    profile_end = float(max(distances)) if len(distances) else 1000.0
    int_distances = [v[0] for v in intersections.values() if v[0] < 1e8]
    x_max = max([profile_end] + int_distances) * 1.04   # 4% padding on the right

    # Fill base (extend to x_max so fill covers full chart)
    fig.add_trace(go.Scatter(
        x=[0, x_max], y=[y_floor, y_floor],
        mode='lines', line=dict(width=0), showlegend=False, hoverinfo='skip'))
    # Terrain (only where we have real data)
    fig.add_trace(go.Scatter(
        x=list(distances), y=elev_arr,
        fill='tonexty', fillcolor='rgba(90,100,80,0.55)',
        line=dict(color='#a5b08a', width=1.5),
        name='Terreno',
        hovertemplate='Dist:%{x:.0f}m  Elev:%{y:.1f}m<extra>Terreno</extra>'
    ))

    # Beam rays — draw from antenna to each lobe's real intersection,
    # even if that point is beyond the terrain profile
    for lobe_name, lc, ll in [
        ('upper',   '#e74c3c', 'Sup'),
        ('central', '#f39c12', 'Cen'),
        ('lower',   '#00bc8c', 'Inf'),
    ]:
        off        = {'upper': -vbeam/2, 'central': 0.0, 'lower': vbeam/2}[lobe_name]
        angle      = (tilt + off) * D2R
        int_d_lobe = intersections[lobe_name][0]

        # Build ray using terrain sample points up to intersection,
        # then append the exact intersection endpoint
        clip_x, clip_y = [0.0], [ant_abs]   # always start at antenna
        for d in distances:
            if d <= 0:
                continue
            if d >= int_d_lobe:
                break
            clip_x.append(float(d))
            clip_y.append(ant_abs - d * math.tan(angle))
        # Always add the precise intersection endpoint
        clip_x.append(float(int_d_lobe))
        clip_y.append(ant_abs - int_d_lobe * math.tan(angle))

        fig.add_trace(go.Scatter(
            x=clip_x, y=clip_y, mode='lines',
            line=dict(color=lc, width=1.5, dash='dash'),
            name=ll, hoverinfo='skip'
        ))

    # Intersection markers (always plotted — x_max is wide enough to show them)
    for lobe_name, (int_d, int_e) in intersections.items():
        lc = {'upper': '#e74c3c', 'central': '#f39c12', 'lower': '#00bc8c'}[lobe_name]
        ls = {'upper': 'S', 'central': 'C', 'lower': 'I'}[lobe_name]
        fig.add_trace(go.Scatter(
            x=[int_d], y=[int_e], mode='markers+text',
            marker=dict(size=9, color=lc, symbol='x-open', line=dict(width=2)),
            text=[f'{ls}{int_d:.0f}m'], textposition='top center',
            textfont=dict(size=7, color=lc), showlegend=False,
            hovertemplate=f'{ls}: {int_d:.0f}m | {int_e:.1f}m<extra></extra>'
        ))

    # Antenna mast
    fig.add_shape(type='line', x0=0, x1=0, y0=site_elev, y1=ant_abs,
                  line=dict(color=color, width=2.5))
    fig.add_trace(go.Scatter(
        x=[0], y=[ant_abs], mode='markers+text',
        marker=dict(size=10, color=color, symbol='triangle-up'),
        text=[f'{ant_abs:.0f}m'], textposition='top right',
        textfont=dict(size=7, color=color), name='Ant',
        hovertemplate=f'MSL:{ant_abs:.1f}m<extra></extra>'
    ))

    # Y-axis range: include all beam ray heights up to their intersection
    relevant_beam_y = []
    for ln in ['upper', 'central', 'lower']:
        off        = {'upper': -vbeam/2, 'central': 0.0, 'lower': vbeam/2}[ln]
        angle      = (tilt + off) * D2R
        int_d_lobe = intersections[ln][0]
        # Sample beam height at a few points up to intersection
        for d in list(distances) + [int_d_lobe]:
            if d > int_d_lobe:
                break
            relevant_beam_y.append(ant_abs - d * math.tan(angle))
        # Include height at the intersection itself
        relevant_beam_y.append(ant_abs - int_d_lobe * math.tan(angle))

    all_y  = elev_arr + relevant_beam_y + [ant_abs, site_elev]
    y_lo   = min(all_y)
    y_hi   = max(all_y)
    y_span = max(y_hi - y_lo, ant_agl * 2, 50)
    y_pad  = y_span * 0.15

    fig.update_layout(
        title=dict(text=f"<b style='color:{color}'>{sector_label}</b>",
                   font=dict(size=10), x=0.01, y=0.97),
        xaxis=dict(title='Distancia (m)', range=[0, x_max], autorange=False),
        yaxis=dict(title='Elev (m MSL)', range=[y_lo - y_pad, y_hi + y_pad],
                   autorange=False, tickformat='.0f'),
        template='plotly_dark',
        paper_bgcolor='rgba(0,0,0,0)',
        plot_bgcolor='rgba(15,20,25,0.90)',
        legend=dict(orientation='h', y=-0.25, font=dict(size=7)),
        margin=dict(l=55, r=5, t=20, b=45),
        hovermode='x unified'
    )
    return fig


@app.callback(
    Output('map-figure-store',    'data'),
    Output('terrain-chart-s1',   'figure'),
    Output('terrain-chart-s2',   'figure'),
    Output('terrain-chart-s3',   'figure'),
    Output('results-cards',      'children'),
    Output('site-elev-display',  'children'),
    Output('analysis-store',     'data'),
    Output('status-alert',       'children'),
    Output('loading-output',     'children'),
    Output('intersections-store','data'),
    Output('elevations-store',   'data'),
    Output('empty-fields-modal', 'is_open'),
    Output('modal-body-text',    'children'),
    Input('generate-btn',        'n_clicks'),
    # Site / global
    State('lat-input',           'value'),
    State('lon-input',           'value'),
    State('terrain-samples',     'value'),
    State('profile-mode',        'value'),
    State('manual-profile-length','value'),
    State('terrain-dataset',     'value'),
    State('site-select',         'value'),
    # Sector 1
    State('s1-cell-name',        'value'),
    State('s1-azimuth',          'value'),
    State('s1-radio',            'value'),
    State('s1-altura',           'value'),
    State('s1-tipo',             'value'),
    State('s1-hbw',              'value'),
    State('s1-vbw',              'value'),
    State('s1-tilt-mec',         'value'),
    State('s1-tilt-elec',        'value'),
    # Sector 2
    State('s2-cell-name',        'value'),
    State('s2-azimuth',          'value'),
    State('s2-radio',            'value'),
    State('s2-altura',           'value'),
    State('s2-tipo',             'value'),
    State('s2-hbw',              'value'),
    State('s2-vbw',              'value'),
    State('s2-tilt-mec',         'value'),
    State('s2-tilt-elec',        'value'),
    # Sector 3
    State('s3-cell-name',        'value'),
    State('s3-azimuth',          'value'),
    State('s3-radio',            'value'),
    State('s3-altura',           'value'),
    State('s3-tipo',             'value'),
    State('s3-hbw',              'value'),
    State('s3-vbw',              'value'),
    State('s3-tilt-mec',         'value'),
    State('s3-tilt-elec',        'value'),
    prevent_initial_call=True
)
def run_analysis(n_clicks, lat_raw, lon_raw, n_samples, profile_mode, manual_length, dataset, site_name,
                 # S1
                 s1_name, s1_az, s1_radio, s1_alt, s1_tipo, s1_hbw, s1_vbw, s1_tmec, s1_telec,
                 # S2
                 s2_name, s2_az, s2_radio, s2_alt, s2_tipo, s2_hbw, s2_vbw, s2_tmec, s2_telec,
                 # S3
                 s3_name, s3_az, s3_radio, s3_alt, s3_tipo, s3_hbw, s3_vbw, s3_tmec, s3_telec):

    def empty_fig(msg=''):
        f = go.Figure()
        f.update_layout(template='plotly_dark', paper_bgcolor='rgba(0,0,0,0)',
                        plot_bgcolor='rgba(0,0,0,0)')
        if msg:
            f.add_annotation(text=msg, xref='paper', yref='paper', x=0.5, y=0.5,
                             showarrow=False, font=dict(color='#555', size=11))
        return f

    NO_CHANGE = (None, empty_fig(), empty_fig(), empty_fig(),
                 [], html.Small("—"), None, None, None, None, None)

    # ── Validate cell names ───────────────────────────────────
    names_raw = [s1_name, s2_name, s3_name]
    empty_sectors = [i+1 for i, n in enumerate(names_raw) if not (n and str(n).strip())]
    all_empty = len(empty_sectors) == 3

    # If ALL empty → block completely
    if all_empty:
        modal_text = html.Div([
            html.P([html.Strong("Ningún sector tiene Cell Name."),
                    " Ingrese al menos un nombre de celda para generar el análisis."]),
        ])
        return (*NO_CHANGE, True, modal_text)

    # If SOME empty → show informational alert and continue (skip those sectors)
    show_modal = len(empty_sectors) > 0
    modal_text = html.Div([
        html.P([html.I(className="fas fa-info-circle me-2", style={"color": "#3498db"}),
                "Los siguientes sectores no tienen Cell Name y ",
                html.Strong("serán omitidos:"),]),
        html.Ul([html.Li(f"Sector {i}", style={"color": "#f39c12"}) for i in empty_sectors]),
        html.P("Los sectores con nombre serán generados normalmente.",
               style={"color": "#aaa", "fontSize": "0.85rem"}),
    ]) if show_modal else ""

    lat = parse_coord(lat_raw)
    lon = parse_coord(lon_raw)
    if lat is None or lon is None:
        alert = dbc.Alert("Latitud / Longitud inválidas", color="danger",
                          style={'fontSize': '0.78rem'})
        return (None, empty_fig(), empty_fig(), empty_fig(),
                [], html.Small("—"), None, alert, None, None, None, False, "")

    n_samples   = int(n_samples) if n_samples else 80
    dataset     = dataset or 'srtm90m'
    profile_m   = float(manual_length) if manual_length and profile_mode=='manual' else 5500.0

    # Site elevation (shared for all 3 sectors)
    site_elev = get_site_elevation(lat, lon, dataset)

    # Build sector definitions
    raw_sectors = [
        dict(cell_name=s1_name, azimuth=s1_az, radio=s1_radio, altura=s1_alt,
             tipo=s1_tipo, h_beamwidth=s1_hbw, v_beamwidth=s1_vbw,
             tilt_mecanico=s1_tmec, tilt_electrico=s1_telec),
        dict(cell_name=s2_name, azimuth=s2_az, radio=s2_radio, altura=s2_alt,
             tipo=s2_tipo, h_beamwidth=s2_hbw, v_beamwidth=s2_vbw,
             tilt_mecanico=s2_tmec, tilt_electrico=s2_telec),
        dict(cell_name=s3_name, azimuth=s3_az, radio=s3_radio, altura=s3_alt,
             tipo=s3_tipo, h_beamwidth=s3_hbw, v_beamwidth=s3_vbw,
             tilt_mecanico=s3_tmec, tilt_electrico=s3_telec),
    ]

    # ── MAP figure ──────────────────────────────────────────
    fig_map = go.Figure()
    fig_map.add_trace(go.Scattermapbox(
        lat=[lat], lon=[lon], mode='markers+text',
        marker=dict(size=14, color='#ffffff'),
        text=[site_name or 'Sitio'], textposition='top right',
        name='Sitio',
        hovertemplate=f"<b>Sitio</b><br>{lat:.8f}, {lon:.8f}<br>Elev:{site_elev:.1f}m MSL<extra></extra>"
    ))

    # Compute per sector and build terrain charts
    terrain_figs  = []
    all_ints      = {}
    all_elevs     = []
    store_sectors = []

    # Lobe colors (fixed — same across all sectors for upper/central/lower)
    LOBE_COLORS = {
        'upper':   '#e74c3c',
        'central': '#f39c12',
        'lower':   '#00bc8c',
    }
    LOBE_LABELS = {'upper': 'Sup', 'central': 'Cen', 'lower': 'Inf'}

    for idx, (sec, color) in enumerate(zip(raw_sectors, SECTOR_COLORS)):
        s_idx = idx + 1
        # Skip sectors with no cell name
        if not (sec.get('cell_name') and str(sec.get('cell_name','')).strip()):
            terrain_figs.append(empty_fig('Sin Cell Name'))
            continue
        def _fv(val, default=0.0):
            """Safe float — returns default only when val is None/empty, NOT when val==0."""
            if val is None or val == '': return default
            try: return float(val)
            except: return default

        az    = _fv(sec.get('azimuth'),       0.0)
        alt   = _fv(sec.get('altura'),        45.0)
        hbw   = _fv(sec.get('h_beamwidth'),   65.0)
        vbw   = _fv(sec.get('v_beamwidth'),   7.0)
        tmec  = _fv(sec.get('tilt_mecanico'), 0.0)
        telec = _fv(sec.get('tilt_electrico'),0.0)
        tilt  = tmec + telec   # total tilt = mechanical + electrical
        tipo  = str(sec.get('tipo') or 'NORMAL').strip().upper()
        cell  = str(sec.get('cell_name') or f'S{s_idx}').strip()

        # Theoretical lobes
        lobes = lobe_theoretical_distances(tilt, alt, vbw)
        finite = [v for v in lobes.values() if v != float('inf')]
        if profile_mode == 'auto':
            prof_len = max(finite + [500]) * 1.3
        else:
            prof_len = profile_m

        # Terrain profile along sector azimuth
        distances, lats_p, lons_p, elevations = get_terrain_profile(
            lat, lon, az, prof_len, n_samples, dataset
        )
        if idx == 0:
            all_elevs = list(elevations)

        # Real beam-terrain intersections
        ints = beam_ground_intersections(distances, elevations, site_elev, alt, tilt, vbw)
        all_ints[f's{s_idx}'] = {k: list(v) for k, v in ints.items()}

        # ── Draw sectors on MAP using REAL intersection distances ──
        subsectors = get_subsectors(az, tipo)

        if subsectors:
            # MM / SAO — use central intersection distance for sub-sectors
            d_real_central = ints['central'][0]
            for sub_az, sub_hbw in subsectors:
                p_lats, p_lons = sector_polygon(lat, lon, sub_az, d_real_central, sub_hbw)
                fig_map.add_trace(go.Scattermapbox(
                    lat=p_lats, lon=p_lons,
                    mode='lines', fill='toself',
                    fillcolor=hex_to_rgba(color, 0.22),
                    line=dict(color=color, width=1.5),
                    name=f"{cell} {tipo} {sub_az:.0f}°",
                    hovertemplate=(f"<b>{cell} ({tipo})</b><br>"
                                   f"Az:{sub_az:.0f}° HBW:{sub_hbw}°<br>"
                                   f"Dist central:{d_real_central:.0f}m<extra></extra>")
                ))
        else:
            # Normal sector — draw 3 lóbulos, each sized to its REAL intersection distance
            for lname in ['upper', 'central', 'lower']:
                d_real = ints[lname][0]      # ← real terrain intersection
                lc     = LOBE_COLORS[lname]
                ll     = LOBE_LABELS[lname]
                alpha  = 0.28 if lname == 'central' else 0.15
                lw     = 2.0  if lname == 'central' else 1.0
                p_lats, p_lons = sector_polygon(lat, lon, az, d_real, hbw)
                fig_map.add_trace(go.Scattermapbox(
                    lat=p_lats, lon=p_lons,
                    mode='lines', fill='toself',
                    fillcolor=hex_to_rgba(lc, alpha),
                    line=dict(color=lc, width=lw),
                    name=f"{cell} {ll}",
                    hovertemplate=(f"<b>{cell} — {ll}</b><br>"
                                   f"Az:{az:.1f}°  Dist real:{d_real:.0f}m<extra></extra>")
                ))

        # ── Intersection POINTS on map (upper / central / lower) ──
        for lname, (int_d, int_e) in ints.items():
            lc = LOBE_COLORS[lname]
            ll = LOBE_LABELS[lname]
            il, io = destination_point(lat, lon, az, int_d)
            fig_map.add_trace(go.Scattermapbox(
                lat=[il], lon=[io], mode='markers',
                marker=dict(size=10, color=lc,
                            symbol='circle'),
                name=f"{cell} ∩{ll}",
                hovertemplate=(f"<b>{cell} — Int.{ll}</b><br>"
                               f"Dist:{int_d:.0f}m<br>"
                               f"Elev:{int_e:.1f}m MSL<extra></extra>")
            ))

        # Profile path on map (faint line along azimuth)
        fig_map.add_trace(go.Scattermapbox(
            lat=lats_p, lon=lons_p, mode='lines',
            line=dict(color=hex_to_rgba(color, 0.20), width=1),
            name=f'Perfil S{s_idx}', hoverinfo='skip'
        ))

        # Terrain figure for this sector
        tf = build_terrain_figure(
            distances, elevations, site_elev, alt, tilt, vbw, ints,
            color, f"S{s_idx}: {cell}  Az:{az:.0f}°"
        )
        terrain_figs.append(tf)

        store_sectors.append({
            'cell_name': cell,
            'azimuth':   az, 'altura': alt, 'radio': sec.get('radio', ''),
            'tipo':      tipo, 'h_beamwidth': hbw, 'v_beamwidth': vbw,
            'tilt_mecanico': tmec, 'tilt_electrico': telec,
            'tilt': tilt, 'site_elev': site_elev,
            'lobes': {k: (v if v != float('inf') else -1) for k, v in lobes.items()},
            'ints':  {k: list(v) for k, v in ints.items()},
            # Store profile for PDF chart rendering
            'profile_distances':  [float(d) for d in distances],
            'profile_elevations': [float(e) for e in elevations],
        })

    # Map layout
    fig_map.update_layout(
        mapbox=dict(
            style='white-bg',
            layers=[{
                'below': 'traces',
                'sourcetype': 'raster',
                'source': [
                    'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
                ],
            }],
            center=dict(lat=lat, lon=lon),
            zoom=12,
        ),
        margin=dict(l=0, r=0, t=0, b=0),
        template='plotly_dark',
        paper_bgcolor='#0d0d0d',
        legend=dict(orientation='h', y=0.01, x=0.01,
                    bgcolor='rgba(0,0,0,0.55)',
                    font=dict(size=8, color='#ccc')),
        uirevision='map'
    )

    # ── RESULTS PANEL ────────────────────────────────────────
    def row(label, value, color='#d0d0d0'):
        return html.Div([
            html.Span(label + ': ', style={'color': '#777', 'fontSize': '0.72rem'}),
            html.Span(value, style={'color': color, 'fontWeight': '600', 'fontSize': '0.73rem'}),
        ], className="mb-1")

    def fmt(d):
        return f"{d:.0f} m" if d != float('inf') and d > 0 else "∞"

    result_blocks = [
        html.Div(f"Sitio: {site_name or '—'}", style={**SEC_HEAD, 'marginTop': 0}),
        row("Lat", f"{lat:.8f}", '#7fb3d3'),
        row("Lon", f"{lon:.8f}", '#7fb3d3'),
        row("Elev. sitio", f"{site_elev:.1f} m MSL", '#f39c12'),
        html.Hr(style={'borderColor': '#2a2a2a', 'margin': '4px 0'}),
    ]
    for idx, (sec, color, ss) in enumerate(zip(raw_sectors, SECTOR_COLORS, store_sectors)):
        result_blocks.append(
            html.Div(f"SECTOR {idx+1} — {sec.get('cell_name') or ''}",
                     style={**SEC_HEAD, 'color': color, 'marginTop': '4px'}))
        result_blocks += [
            row("Azimut",    f"{ss['azimuth']:.1f}°",  color),
            row("Tipo",      ss['tipo'],                '#e0e0e0'),
            row("Altura AGL",f"{ss['altura']:.0f} m",  '#e0e0e0'),
            row("Tilt total",f"{ss['tilt']:.1f}°",     '#e0e0e0'),
            row("HBW/VBW",   f"{ss['h_beamwidth']:.0f}°/{ss['v_beamwidth']:.1f}°", '#aaa'),
            row("Cen. teor.",fmt(ss['lobes']['central']), C['central']),
            row("Int. Sup.", fmt(ss['ints']['upper'][0]),   C['upper']),
            row("Int. Cen.", fmt(ss['ints']['central'][0]), C['central']),
            row("Int. Inf.", fmt(ss['ints']['lower'][0]),   C['lower']),
            html.Hr(style={'borderColor': '#1a1a2a', 'margin': '3px 0'}),
        ]

    results = html.Div(result_blocks)

    elev_display = html.Small(
        [html.I(className="fas fa-mountain me-1", style={'color': '#f39c12'}),
         f"Elev: {site_elev:.1f} m MSL  ({dataset})"],
        style={'color': '#f39c12', 'fontSize': '0.73rem'}
    )

    store = {
        'lat': lat, 'lon': lon,
        'site': site_name or '',
        'dataset': dataset,
        'sectors': store_sectors,
        # legacy compat (use sector 1)
        'azimuth': store_sectors[0]['azimuth'] if store_sectors else 0,
        'tilt':    store_sectors[0]['tilt']    if store_sectors else 0,
        'ant_agl': store_sectors[0]['altura']  if store_sectors else 45,
        'vbeam':   store_sectors[0]['v_beamwidth'] if store_sectors else 9,
        'h_bw':    store_sectors[0]['h_beamwidth'] if store_sectors else 65,
        'site_elev': site_elev,
        'lobes':   store_sectors[0]['lobes']   if store_sectors else {},
        'profile_m': profile_m, 'n_samples': n_samples,
        'profile_mode': profile_mode, 'calc_mode': 'distance',
    }

    status = dbc.Alert(
        [html.I(className="fas fa-check-circle me-2"),
         f"Análisis completado — Sitio: {site_name or '—'} | Elev: {site_elev:.1f} m MSL"],
        color="success", dismissable=True, duration=6000,
        style={'fontSize': '0.75rem', 'padding': '6px 10px'}
    )

    # Ensure we always have 3 terrain charts
    while len(terrain_figs) < 3:
        terrain_figs.append(empty_fig())

    return (fig_map,
            terrain_figs[0], terrain_figs[1], terrain_figs[2],
            results, elev_display, store, status, None,
            all_ints, all_elevs,
            show_modal, modal_text)


# ─────────────────────────────────────────────────────────────
# MAP RENDER CALLBACK
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('coverage-map', 'figure'),
    Input('map-figure-store', 'data'),
    Input('ruler-map-store',  'data'),
    prevent_initial_call=True
)
def render_coverage_map(base_fig, ruler_fig):
    triggered = callback_context.triggered[0]['prop_id'] if callback_context.triggered else ''
    if 'ruler-map-store' in triggered and ruler_fig is not None:
        return ruler_fig
    if 'map-figure-store' in triggered and base_fig is not None:
        return base_fig
    from dash.exceptions import PreventUpdate
    raise PreventUpdate


# ─────────────────────────────────────────────────────────────
# RULER
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('ruler-store',     'data'),
    Output('ruler-result',    'children'),
    Output('ruler-map-store', 'data'),
    Input('coverage-map',     'clickData'),
    State('ruler-store',      'data'),
    State('coverage-map',     'figure'),
    State('ruler-btn',        'n_clicks'),
    prevent_initial_call=True
)
def ruler_click(click_data, ruler_store, current_fig, ruler_active):
    if not ruler_active or ruler_active % 2 == 0:
        return ruler_store, html.Span("Regla inactiva.", style={'color': '#555'}), None
    if not click_data:
        return ruler_store, html.Span("Haz clic...", style={'color': '#888'}), None

    pt        = click_data['points'][0]
    click_lat = pt.get('lat')
    click_lon = pt.get('lon')
    if click_lat is None or click_lon is None:
        return ruler_store, html.Span("Clic fuera.", style={'color': '#888'}), None

    store = ruler_store or {}
    if 'pt1' not in store:
        store['pt1'] = {'lat': click_lat, 'lon': click_lon}
        return store, html.Span(f"Origen: {click_lat:.6f}, {click_lon:.6f}  → clic destino",
                                 style={'color': '#f39c12'}), None

    p1 = store['pt1']
    lat1, lon1 = p1['lat'], p1['lon']
    lat2, lon2 = click_lat, click_lon

    R   = EARTH_RADIUS
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi   = math.radians(lat2 - lat1)
    dlambda= math.radians(lon2 - lon1)
    a = math.sin(dphi/2)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dlambda/2)**2
    dist_m = 2 * R * math.asin(math.sqrt(a))
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1)*math.sin(phi2) - math.sin(phi1)*math.cos(phi2)*math.cos(dlambda)
    az = (math.degrees(math.atan2(y, x)) + 360) % 360

    fig = go.Figure(current_fig)
    fig.data = tuple(t for t in fig.data if getattr(t, 'name', '') != '📏 Regla')
    fig.add_trace(go.Scattermapbox(
        lat=[lat1, lat2], lon=[lon1, lon2],
        mode='lines+markers+text',
        line=dict(color='#f1c40f', width=3),
        marker=dict(size=[10, 10], color=['#f1c40f', '#e74c3c']),
        text=['', f'{dist_m/1000:.2f}km / {az:.1f}°'],
        textposition='top right',
        textfont=dict(size=11, color='#f1c40f'),
        name='📏 Regla',
    ))

    result = html.Div([
        html.Div([html.Span("Distancia: ", style={'color': '#888'}),
                  html.Span(f"{dist_m:.0f} m  ({dist_m/1000:.3f} km)",
                            style={'color': '#f1c40f', 'fontWeight': '700'})]),
        html.Div([html.Span("Azimut: ", style={'color': '#888'}),
                  html.Span(f"{az:.2f}°", style={'color': '#e74c3c', 'fontWeight': '700'})]),
    ])
    return {}, result, fig.to_dict()


@app.callback(
    Output('ruler-btn', 'color'),
    Output('ruler-btn', 'children'),
    Input('ruler-btn',  'n_clicks'),
    prevent_initial_call=True
)
def toggle_ruler(n):
    if n and n % 2 == 1:
        return 'warning', [html.I(className="fas fa-ruler me-2"), "Regla ACTIVA"]
    return 'secondary', [html.I(className="fas fa-ruler me-2"), "Activar Regla"]


# ─────────────────────────────────────────────────────────────
# MODAL CLOSE CALLBACK
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('empty-fields-modal', 'is_open', allow_duplicate=True),
    Input('modal-close-btn', 'n_clicks'),
    prevent_initial_call=True
)
def close_modal(n):
    return False


# ─────────────────────────────────────────────────────────────
# PDF DOWNLOAD — pure Dash callback, no JS fetch needed
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('download-pdf', 'data'),
    Input('download-pdf-btn', 'n_clicks'),
    State('analysis-store', 'data'),
    prevent_initial_call=True
)
def download_pdf_callback(n_clicks, store):
    if not store:
        return None
    try:
        pdf_bytes = generate_pdf_report(store)
        site  = (store.get('site') or 'site').replace(' ', '_')
        fname = f"coverage_{site}_{store.get('lat',0):.4f}_{store.get('lon',0):.4f}.pdf"
        import base64
        b64 = base64.b64encode(pdf_bytes).decode()
        return dict(content=b64, filename=fname, base64=True, type='application/pdf')
    except Exception as e:
        import traceback; traceback.print_exc()
        return None


# ─────────────────────────────────────────────────────────────
# KML DOWNLOAD
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('download-kml', 'data'),
    Input('download-kml-btn', 'n_clicks'),
    State('analysis-store',   'data'),
    prevent_initial_call=True
)
def download_kmz(n_clicks, store):
    if not store or not store.get('sectors'):
        return None
    kmz_bytes = generate_kmz_all_sectors(store)
    site  = store.get('site', 'site') or 'site'
    fname = f"{site}_{store.get('lat',0):.5f}_{store.get('lon',0):.5f}.kmz"
    # dcc.Download needs base64 for binary files
    import base64
    b64 = base64.b64encode(kmz_bytes).decode()
    return dict(
        content=b64,
        filename=fname,
        base64=True,
        type='application/vnd.google-earth.kmz'
    )


# ─────────────────────────────────────────────────────────────
# RUN
# ─────────────────────────────────────────────────────────────

# Expose Flask server for gunicorn (Render / production)
server = app.server

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=8050)
