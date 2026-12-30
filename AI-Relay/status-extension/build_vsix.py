"""Build the local extension without VSCE, installation, or network access."""
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
FILES = ("package.json", "extension.js", "README.md")


def xml(element):
    return ET.tostring(element, encoding="utf-8", xml_declaration=True)


def build():
    payload = {"extension/" + name: (ROOT / name).read_bytes() for name in FILES}
    pkg = json.loads(payload["extension/package.json"])
    types = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
    for ext, mime in [("vsixmanifest", "text/xml"), ("json", "application/json"),
                      ("js", "application/javascript"), ("md", "text/markdown")]:
        ET.SubElement(types, "Default", Extension=ext, ContentType=mime)
    payload["[Content_Types].xml"] = xml(types)
    manifest = ET.Element("PackageManifest", Version="2.0.0",
                          xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011")
    meta = ET.SubElement(manifest, "Metadata")
    ET.SubElement(meta, "Identity", Language="ko-KR", Id=pkg["name"],
                  Version=pkg["version"], Publisher=pkg["publisher"])
    ET.SubElement(meta, "DisplayName").text = pkg["displayName"]
    ET.SubElement(meta, "Description", {"xml:space": "preserve"}).text = pkg["description"]
    ET.SubElement(meta, "Categories").text = ",".join(pkg["categories"])
    props = ET.SubElement(meta, "Properties")
    for key, value in [("Engine", pkg["engines"]["vscode"]),
                       ("ExtensionKind", ",".join(pkg["extensionKind"])),
                       ("LocalizedLanguages", "")]:
        ET.SubElement(props, "Property", Id="Microsoft.VisualStudio.Code." + key, Value=value)
    install = ET.SubElement(manifest, "Installation")
    ET.SubElement(install, "InstallationTarget", Id="Microsoft.VisualStudio.Code")
    ET.SubElement(manifest, "Dependencies")
    assets = ET.SubElement(manifest, "Assets")
    for kind, name in [("Code.Manifest", "package.json"), ("Services.Content.Details", "README.md")]:
        ET.SubElement(assets, "Asset", Type="Microsoft.VisualStudio." + kind,
                      Path="extension/" + name, Addressable="true")
    payload["extension.vsixmanifest"] = xml(manifest)
    dest = ROOT / (pkg["name"] + "-" + pkg["version"] + ".vsix")
    with ZipFile(dest, "w") as archive:
        for name, data in payload.items():
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    with ZipFile(dest) as archive:
        assert archive.testzip() is None
        assert {name: archive.read(name) for name in archive.namelist()} == payload
        for name in ("[Content_Types].xml", "extension.vsixmanifest"):
            ET.fromstring(archive.read(name))
    print("Verified", dest.name, "with", len(payload), "files")


if __name__ == "__main__":
    build()
