"""TAK users as force tracks: one NFFI (STANAG 5527) or FFI (APP-11 Edition D) message for each position, as SitaWare's IP1 Client reads them.

SitaWare draws the friendly force from these messages, not from an NVG feed. Pure: a record in, the bytes for the socket out. Only a TAK user is a
force track (ground_unit.is_tak_client); a marker that a user placed is not. Each message stands behind the 16-byte IP1 header. The structure of
both is what a live SitaWare 6.21 writes itself (docs/references/nffi/NFFI.md); it takes whichever of the two arrives. It draws the letter symbol
of both; the numeric person symbol of APP-6(D), which only FFI can carry, was accepted there but drawn as a plain frame.

This is the one writer of both messages: direct mode sends them as `nffi` and `ffi` frame them, and the gateway's nffi_layer and ffi_layer take
the `*_document` forms and frame them by their own settings.
"""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.sax.saxutils import escape

from protocols.vendors.random import finite, ground_unit

SUBSYSTEM = "TAK"
XML_DECLARATION = b'<?xml version="1.0" encoding="UTF-8"?>\n'
ID, TEXT = r"A-Za-z0-9.,:*\-", r"A-Za-z0-9.,:*\- "                       # what the NFFI schema allows in an identifier and in a name
_SECURITY = {"secPolicyName": "0", "secClassification": "UNCLASSIFIED", "secCategory": "0"}     # as SitaWare writes them


@dataclass(frozen=True)
class Sender:
    """Who sends the tracks, and in which form."""
    system: str                          # the name of the source system in every message
    country: str | None = "XXX"          # three letters; None leaves the NFFI element out
    version: str = "1.3"                 # of NFFI: 1.3 or 1.4
    symbols: str = "APP-6(B)"            # of FFI: APP-6(B) or APP-6(D)
    clean_role_first: bool = False       # NFFI remark, the gateway's form: team and role are cleaned before an emergency goes in front


def _clean(text, allowed: str, limit: int) -> str:
    return re.sub("[^{}]".format(allowed), "-", str(text or ""))[:limit]


def _position(track: dict) -> tuple[float, float] | None:
    lat, lon = finite.number(track.get("lat_deg")), finite.number(track.get("lon_deg"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 < lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon


def _report_time(track: dict, now: float) -> float:
    """When the user was there: the CoT's own time, else the record's. The header holds 32-bit seconds: a value outside them is no time."""
    for value in (finite.number(track.get("cot_time_epoch_s")), finite.number(track.get("_ts"))):
        if value and 0 < value < 2 ** 32:
            return value
    return now


def _dimension(track: dict) -> str:
    """G, A or S: where the user is, from the CoT type (a-f-A-C-F is in the air)."""
    parts = str(track.get("cot_type") or "").upper().split("-")
    return parts[2] if len(parts) > 2 and parts[2] in ("A", "S") else "G"


def unit_symbol(track: dict) -> str:
    """The 15-letter APP-6 symbol: a friendly team with the function of the user's role, infantry when the role says nothing; in the air or at sea
    the plain friend. A field of 15 letters cannot hold the numeric person symbol."""
    dimension = _dimension(track)
    if dimension != "G":
        return "SF{}P-----------".format(dimension)
    return "SFGP{}-{}---".format(ground_unit.tak_function(track.get("cot_type"), track.get("tak_role")) or "UCI---", ground_unit.ECHELON_TEAM)


def _numeric_symbol(track: dict) -> str:
    """APP-6(D): a dismounted individual on land, else the plain friend of the set for the air (01) or the sea surface (30)."""
    symbol_set = {"A": "01", "S": "30"}.get(_dimension(track))
    return "1003{}{}".format(symbol_set, "0" * 14) if symbol_set else ground_unit.tak_individual_sidc(track.get("cot_type"), track.get("tak_role"))


def ip1_header(message_type: int, length: int, when: float, system: int = 0, subsystem: int = 0, country: int = 0) -> bytes:
    """The 16 bytes SitaWare writes in front of each NFFI (type 0x04) or FFI (type 0x14) document; SitaWare 6.21 accepts 0 as the numbers."""
    return (bytes([message_type, 0, 0, 0]) + int(when).to_bytes(4, "big") + bytes([system, subsystem]) + country.to_bytes(2, "big")
            + b"\x01\x00" + length.to_bytes(2, "big"))


def _framed(message_type: int, found: tuple[bytes, float] | None) -> bytes | None:
    if found is None:
        return None
    body, when = found
    document = XML_DECLARATION + body + b"\n"
    return ip1_header(message_type, len(document), when) + document


def _force_track(track: dict) -> tuple | None:
    """(identifier, name, position) of a TAK user that can be drawn, else None."""
    uid, position = _clean(track.get("uid"), ID, 60), _position(track)
    if not uid or position is None or not ground_unit.is_tak_client(track):
        return None
    return uid, _clean(track.get("callsign") or track.get("uid"), TEXT, 21).strip(), position


def nffi(track: dict, sender: Sender, now: float | None = None) -> bytes | None:
    """One NFFIMessage behind its IP1 header, or None when the record is no TAK user with a position."""
    return _framed(0x04, nffi_document(track, sender, now))


def nffi_document(track: dict, sender: Sender, now: float | None = None) -> tuple[bytes, float] | None:
    """(the NFFIMessage element, the time of the report), or None when the record is no TAK user with a position."""
    found = _force_track(track)
    if found is None:
        return None
    (uid, name, (lat, lon)), when = found, _report_time(track, now or time.time())

    def sub(parent, tag, text=None, **attributes):
        element = ET.SubElement(parent, tag, attributes)
        element.text = None if text is None else str(text)
        return element

    root = ET.Element("NFFIMessage", {"xmlns": "urn:nato:fft:protocols:nffi" + sender.version.replace(".", "")})
    node = sub(root, "track")
    positional = sub(node, "positionalData", **_SECURITY)
    source = sub(positional, "trackSource")
    system = sub(source, "sourceSystem")
    if sender.country is not None:
        sub(system, "country", sender.country)
    sub(system, "system", sender.system)
    sub(system, "subsystem", SUBSYSTEM)
    sub(source, "transponderId", uid)
    sub(positional, "dateTime", finite.utc(when).strftime("%Y%m%d%H%M%S"))
    coordinates = sub(positional, "coordinates")
    sub(coordinates, "latitude", round(lat, 6))
    sub(coordinates, "longitude", round(lon, 6))
    altitude, heading, speed = (finite.number(track.get(field)) for field in ("alt_m", "heading_deg", "speed_ms"))
    if altitude is not None:
        sub(coordinates, "altitude", round(altitude, 1))
    if heading is not None:
        sub(positional, "bearing", round(heading % 360.0, 1))
    if speed is not None:
        sub(positional, "speed", round(max(0.0, speed) * 3.6, 1))
    ident = sub(node, "identificationData", **_SECURITY)
    sub(ident, "unitSymbol", unit_symbol(track))
    if name:
        sub(ident, "unitShortName", name)
    emergency = _clean(track.get("emergency_str"), TEXT, 60).strip()
    remarks = " ".join(str(track.get(key) or "") for key in ("tak_team", "tak_role"))
    cause = "EMERGENCY {} ".format(emergency.upper()) if emergency else ""     # the alert is a flag: its cause goes into the remark
    if sender.clean_role_first:
        remarks = (cause + _clean(remarks, TEXT, 60).strip()).strip()[:60]
    else:
        remarks = _clean(cause + remarks, TEXT, 60).strip()
    if remarks:
        status = sub(node, "operStatusData")
        if emergency:
            sub(status, "alert", "true")
        sub(status, "remarks", remarks)
    return ET.tostring(root, encoding="utf-8"), when


def _ffi_time(when: float) -> str:
    return finite.utc(when).strftime(
        "<Year4Digit>%Y</Year4Digit><MonthNumeric>%m</MonthNumeric><Day>%d</Day><TimeDelimiter>T</TimeDelimiter><HourTime>%H</HourTime>"
        "<MinuteTime>%M</MinuteTime><SecondTime>%S</SecondTime><TimeZoneZulu>Z</TimeZoneZulu>")


def _ffi_angle(name: str, value: float, width: int, hemispheres: str) -> str:
    degrees, minutes = divmod(round(abs(value) * 60.0, 3), 60.0)             # rounded first, or 59.9996 is written as 60.000
    return "<{0}Degrees>{1:0{2}d}</{0}Degrees><{0}Minutes04DecimalPlaces>{3:06.3f}</{0}Minutes04DecimalPlaces><{4}>{5}</{4}>".format(
        name, int(degrees), width, minutes, name.replace("ude", "udinalHemisphere"), hemispheres[value < 0])


def ffi(track: dict, sender: Sender, now: float | None = None) -> bytes | None:
    """One FriendlyForceInformation message behind its IP1 header, or None when the record is no TAK user with a position."""
    return _framed(0x14, ffi_document(track, sender, now))


def ffi_document(track: dict, sender: Sender, now: float | None = None) -> tuple[bytes, float] | None:
    """(the FriendlyForceInformation element, the time of the report), or None when the record is no TAK user with a position."""
    found = _force_track(track)
    if found is None:
        return None
    now = now or time.time()
    (uid, name, (lat, lon)), when = found, _report_time(track, now)
    label = "<SecurityClassificationExtended>UNCLASSIFIED</SecurityClassificationExtended>"
    symbol = _numeric_symbol(track) if sender.symbols.upper().startswith("APP-6(D") else unit_symbol(track)
    body = (
        '<mtf:FriendlyForceInformation xmlns:mtf="urn:nato:mtf:app-11(d):1:ffi" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" mtfid="FFI">'
        "<MessageIdentifier><MessageTextFormatIdentifier>FFI</MessageTextFormatIdentifier><Standard>APP-11(D)</Standard><Version>1</Version>"
        "<Originator>{country}</Originator><ReferenceTimeOfPublication><DateTimeIso>{published}</DateTimeIso></ReferenceTimeOfPublication>"
        "<MessageSecurityPolicy>0</MessageSecurityPolicy>"
        "<MessageClassification>{label}</MessageClassification><MessageSecurityCategory>0</MessageSecurityCategory></MessageIdentifier>"
        "<GeodeticDatum><GeodeticDatum>WGE</GeodeticDatum></GeodeticDatum>"
        "<TrackInformation><TrackSource><TransponderId>{uid}</TransponderId><System>{system}</System><Subsystem>{subsystem}</Subsystem></TrackSource>"
        "<TrackSecurityLabel><TrackSecurityPolicy>0</TrackSecurityPolicy><TrackSecurityClassification>{label}</TrackSecurityClassification>"
        "<TrackSecurityCategory>0</TrackSecurityCategory><BlueDotSecurityClassification>{label}</BlueDotSecurityClassification>"
        "<BlueDotSecurityCategory>0</BlueDotSecurityCategory><DetailsSecurityClassification>{label}</DetailsSecurityClassification>"
        "<DetailsSecurityCategory>0</DetailsSecurityCategory></TrackSecurityLabel>"
        "<TrackPositionalData><Time>{time}</Time><Location>{lat}<Hyphen>-</Hyphen>{lon}</Location></TrackPositionalData>"
        "<TrackIdentificationData><UnitSymbol>{symbol}</UnitSymbol><SymbolStandard>{symbols}</SymbolStandard>{short}</TrackIdentificationData>"
        "</TrackInformation></mtf:FriendlyForceInformation>"
    ).format(country=escape(sender.country), published=_ffi_time(now), label=label, uid=escape(uid), system=escape(sender.system), subsystem=SUBSYSTEM,
             time=_ffi_time(when), lat=_ffi_angle("Latitude", lat, 2, "NS"), lon=_ffi_angle("Longitude", lon, 3, "EW"), symbol=symbol,
             symbols=escape(sender.symbols), short="<UnitShortName>{}</UnitShortName>".format(escape(name)) if name else "")
    return body.encode("utf-8"), when
