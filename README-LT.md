<div align="center">

# transformer

**Duomenų vertimo engine'as ant Zenoh: kiekvienam protokolui vienas grynas modulis, kuris sensorių ir C2 formatus paverčia normalizuotais takeliais ir atgal.**

[![Zenoh](https://img.shields.io/badge/Zenoh-1.9.0-blue)](https://zenoh.io/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![ATAK](https://img.shields.io/badge/ATAK-CoT-4c9a4c)](https://tak.gov/)
[![SitaWare](https://img.shields.io/badge/SitaWare-NVG%202.0-6c5ce7)](https://systematic.com/)
[![ASTERIX](https://img.shields.io/badge/ASTERIX-39%20categories-0a7ea4)](https://www.eurocontrol.int/asterix)
[![SAPIENT](https://img.shields.io/badge/SAPIENT-BSI%20Flex%20335-8a2be2)](https://www.gov.uk/government/publications/sapient-autonomy-and-sensor-integration)
[![Secrets](https://img.shields.io/badge/secrets-gitleaks-blue)](SECURITY.md)
[![License](https://img.shields.io/badge/License-EUPL--1.2-blue)](LICENSE)

</div>

Maršrutas (`.route.json` failas) nurodo, kokį šaltinį skaityti, kuris protokolo modulis jį dekoduoja, kokios patikros vykdomos ir kur keliauja
rezultatas. In English: [README.md](README.md).

**Protokolai:** ASTERIX (39 kategorijos: visos, kurių specifikacija vieša), SAPIENT BSI Flex 335 v2, STANAG 4586 / 4607 / 4609 / 5516, NFFI, FFI, TAK CoT (XML ir JSON), NVG 2.0, CAP, GeoJSON, JSON,
MQTT JSON, AARTOS, misijų maršrutai, sensorių būsena, kamerų vietos.

Pagal ką parašytas kiekvienas protokolas ir kiek juo galima pasikliauti: [docs/references](docs/references/README.md).

## Diegimas

Reikia Python 3.11 arba naujesnio.

```sh
git clone https://github.com/lk-risb/transformer.git
cd transformer
```

Linux ir macOS:

```sh
python3 -m venv .venv
. .venv/bin/activate
```

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
```

Toliau visose sistemose:

```sh
pip install -r requirements.txt
python tools/generate_protobuf.py
```

Antroji komanda sukuria protobuf failus kataloge `generated/`. Po atnaujinimo paleiskite ją dar kartą. Testai: `pip install pytest`, tada `python -m pytest -q`.

## Paleidimas be Zenoh

Tiesiai iš sensoriaus į TAK Server ir SitaWare HQ:

```sh
python direct.py cat48@udp_listen generic_json@udp_listen:5500 --to tak,sitaware
```

- `ROUTE@SOURCE` yra maršruto įvardytas socket'as (`cat48@udp_listen`) arba bet kuriam maršrutui `tcp_listen:PORT` / `udp_listen:PORT`.
- `--from tak,sitaware` duomenis iš jų ir skaito. Niekas negrįžta į sistemą, iš kurios atėjo.
- `--to nffi` (arba `ffi`) siunčia TAK naudotojus į SitaWare kaip pajėgų sekimo takelius. NVG sraute jų nebūna.
- `--merge` vienam objektui duoda vieną žymeklį: du radarai mato tą patį taikinį arba radaro takelis ir orlaivis turi tą patį ICAO adresą ar squawk'ą.

Kas nejuda (antžeminis sensorius, radaro site'as, figūra, track'as be greičio), į TAK Server siunčiama, kai pasikeičia tai, ką mato user'is, po reconnect'o ir kaip keepalive kas `TAK_KEEPALIVE_S` (60, `0` = kiekvienas pranešimas). Toks objektas client'uose gyvena tris keepalive periodus arba savo paties stale laiką, jei šis ilgesnis. Vėliau prisijungęs TAK client'as jį gauna su kitu keepalive.

Visi nustatymai yra faile [docs/running.md](docs/running.md). Išbandyta tik su pakaitalais, ne su tikru TAK Server ar SitaWare HQ.

## Paleidimas su Zenoh

```sh
python main.py cot cat48@zenoh
```

Programa jungiasi prie `ZENOH_LOCAL_ENDPOINT` (numatytasis `tcp/127.0.0.1:7448`) ir kiekvieną takelį skelbia JSON, SAPIENT ir protobuf formatais.

## Kaip pridėti protokolą

Pridėkite katalogą prie `protocols/vendors/`; variklio keisti nereikia.

1. `<protocol>.py` su `decode(data, origin) -> [(record, hints)]` ir, jei reikia, `encode(...)`. Grynas kodas: be socket'ų, raktų, aplinkos kintamųjų ir failų.
2. Šalia `<protocol>.route.json`: `name`, `protocol`, `input`, `output` ir neprivalomi `sources`, `stages`, `transforms`, `message`.
3. Vienas pavyzdys faile `tests/vectors/<route>/<case>.json`, o jo kilmė faile `tests/vectors/SOURCES.md`. Be jo testas nepraeina.

## Katalogai

```text
engine.py, main.py    maršrutai, šaltiniai, kadrai, skelbimas
direct.py, c2/        be Zenoh: ryšiai su TAK ir SitaWare
protocols/            po katalogą kiekvienam protokolui
layers/               kaip takelis atrodo TAK (CoT) ir SitaWare (NVG)
fusion/               taisyklės: vienam objektui vienas žymeklis
checks.py             dublikatų patikros, radarų ir sensorių privatumas
tools/                laukų ataskaita, nuostolių matrica, ASTERIX patikros, fuzz.py (sugadinti pranešimai kiekvienam decoder'iui)
```

Python kode programa importuojama vardu `translator`.

## Release'ai

`tools/release.sh [major|minor|patch]` sukuria pasirašytą versijos tag'ą ir jį išsiunčia. Paleiskite savo kompiuteryje, švariame `main`.
Pirma paleidžiamas `tools/release-test.sh` (šio repo patikros). Nepavykusi ar praleista patikra tag'ą atmeta.
Nurodykite `NVG_XSD` (NVG 2.0 schemos kopija) ir įdiekite `lxml`.
`--dry-run` patikrina ir tag'o nekuria. Pasirašymo raktas (vieną kartą): žr. `tools/release.sh` pradžią.
