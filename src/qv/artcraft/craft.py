"""Optional ArtCraft tools. Only fixed system binaries can run inside the sandbox."""

import os
from pathlib import Path

NAMES = {
    name.lower(): name
    for name in (
        "AniCraft CADCraft DeckCraft DesignCraft EffectCraft FigCraft FilmCraft GridCraft "
        "LightCraft MailCraft MaterialCraft NoteCraft PdfCraft PhotoCraft SolidCraft "
        "SoundCraft TextureCraft VectorCraft WordCraft"
    ).split()
}
NAMES.update(
    {"artcraft-launcher": "ArtCraft Launcher", "craft-anything": "Craft Anything"}
)
TYPES = dict(
    document="wordcraft",
    spreadsheet="gridcraft",
    presentation="deckcraft",
    pdf="pdfcraft",
    image="photocraft",
    raw="lightcraft",
    vector="vectorcraft",
)
OFFICE = ("wordcraft", "gridcraft", "deckcraft")
EXTENSIONS = {
    "wordcraft": "doc docx docm dotx odt rtf",
    "gridcraft": "xls xlsb xlsx xlsm ods csv tsv",
    "deckcraft": "ppt pptx ppsx pot pps deckcraft",
    "designcraft": "designcraft idml",
    "figcraft": "figcraft fig sketch jam penpot xd",
    "filmcraft": "fcproj mp4 mov mkv webm avi m4v",
    "pdfcraft": "pdf",
    "lightcraft": "arw cr2 cr3 dng nef nrw orf pef raf raw rw2 srw x3f",
    "photocraft": "pcraft psd psb pdn ora kra png jpg jpeg tif tiff bmp webp",
    "vectorcraft": "vectorcraft drawcraft vctemplate ait afdesign afpub ai eps svg svgz",
    "anicraft": "anicraft fla xfl",
    "cadcraft": "dxf dwg dwt",
    "effectcraft": "ecproj",
    "materialcraft": "mcraft sbs mcmat",
    "texturecraft": "tcraft glb gltf fbx dae usd usdc usda usdz abc obj ply stl",
    "solidcraft": "sc solidcraft scprt scasm scdwg scdwgt step stp iges igs 3mf",
    "soundcraft": "scraft mp3 flac wav ogg m4a opus aac aiff",
    "mailcraft": "eml mbox vcf ics",
}
APPS = {
    "." + ext: app
    for app, extensions in EXTENSIONS.items()
    for ext in extensions.split()
}
NATIVE = set("png jpg jpeg tif tiff bmp webp svg svgz pdf obj stl ply glb gltf".split())
CREATIVE = EXTENSIONS.keys() - set(OFFICE) - {"pdfcraft", "mailcraft"}


def executable(app, cli=True):
    if app not in NAMES:
        raise ValueError("Unknown application")
    return "/usr/bin/" + app + ("-cli" if cli else "")


def installed(app, cli=True):
    return os.access(executable(app, cli), os.X_OK)


def enabled(app, settings, feature):
    if app not in NAMES or f"{app}:{feature}" in settings.get(
        "craft_disabled", ""
    ).split("|"):
        return False
    if feature == "preview" and settings.get("enhanced_previews") == "off":
        return False
    return installed(app, feature in ("preview", "convert"))


def renderer(path, settings):
    ext = Path(path).suffix.lower()
    app = APPS.get(ext)
    if app in OFFICE or ext == ".odp":
        if settings.get("office_engine") == "builtin":
            return "builtin"
        if ext == ".odp":
            return "libreoffice"
    if (
        not app
        or app == "mailcraft"
        or (app in ("soundcraft", "filmcraft") and ext not in (".fcproj", ".scraft"))
    ):
        return "builtin"
    kind = next((key for key, value in TYPES.items() if value == app), None)
    choice = settings.get(f"{kind}_renderer", "auto")
    if (ext in (".fbx", ".3mf") and choice == "auto"
            and os.access("/usr/bin/assimp", os.X_OK)):
        return "builtin"
    if choice == "builtin":
        return "builtin"
    if app in OFFICE:
        if choice == "libreoffice" or not enabled(app, settings, "preview"):
            return "libreoffice"
    elif (choice != app and ext[1:] in NATIVE) or not enabled(app, settings, "preview"):
        return "builtin"
    elif (
        settings.get("creative_projects") == "off"
        and kind not in ("raw", "pdf")
        and ext[1:] not in NATIVE
    ):
        return "builtin"
    return app


def cache_key(path, settings):
    engine = renderer(path, settings)
    if engine in NAMES:
        try:
            return f"{engine}-{os.stat(executable(engine)).st_mtime_ns}"
        except OSError:
            pass
    return engine


PROJECT_EXPORTS = {
    "designcraft": {"Export Page PNG": ".png", "Export Book": ".pdf"},
    "figcraft": {"Export Frame": ".png", "Export Page PNG": ".png"},
    "filmcraft": {"Export Video": ".mp4"},
    "photocraft": {"Flatten Image": ".png", "Export Layer": ".png"},
    "lightcraft": {"Develop JPEG": ".jpg"},
    "vectorcraft": {"Export Vector": ".svg", "Export Artboard": ".png"},
    "anicraft": {"Render Frame": ".png"},
    "cadcraft": {"Export Drawing": ".pdf", "Export Vector": ".svg"},
    "effectcraft": {"Render Frame": ".png"},
    "materialcraft": {"Render Material": ".png"},
    "texturecraft": {"Render Model": ".png"},
    "solidcraft": {"Export STL": ".stl"},
    "soundcraft": {"Export Session": ".txt"},
}


EXPORTS = {
    **PROJECT_EXPORTS,
    "wordcraft": {"Export PDF": ".pdf", "Export Text": ".txt"},
    "deckcraft": {
        "Export PDF": ".pdf",
        "Export Slide": ".png",
        "Export Outline": ".md",
    },
    "gridcraft": {"Export PDF": ".pdf", "Export CSV": ".csv"},
    "soundcraft": {"Normalise Audio": ".flac"},
    "pdfcraft": {
        name: ".pdf"
        for name in ("Merge PDFs", "Split PDF", "Rotate Page", "Optimise PDF", "OCR")
    },
}


def exports(app, ext):
    if app == "soundcraft" and ext == ".scraft":
        return PROJECT_EXPORTS[app]
    if APPS.get(ext) != app or (app == "filmcraft" and ext != ".fcproj"):
        return {}
    if app == "deckcraft" and ext not in (".pptx", ".deckcraft", ".ppsx"):
        return {}
    return EXPORTS.get(app, {})
