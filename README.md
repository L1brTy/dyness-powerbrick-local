# Dyness PowerBrick Local (HACS)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=L1brTy&repository=dyness-powerbrick-local&category=integration)

Native **Home Assistant Custom Integration** (zero external dependencies, no Docker, no Mosquitto required) for local monitoring and optional cloud filtering of **Dyness PowerBrick Plus** batteries using the **BL602 WiFi dongle (`DAG-ZH-LV-3.3`)**.

No extra cable to the CAN/RS485 port is needed: the dongle already speaks **plaintext MQTT 3.1.1 (TCP port `1883`)** with `euiot.dyness.com` and sends Pylontech/Dyness ASCII frames (`42H`, `44H`, `62H`, `63H`, `65H`, `93H`, `94H`, `96H`) wrapped in JSON.

> **Disclaimer:** Unofficial community integration, not affiliated with Dyness. Use at your own risk.

---

## Features

- **100% Native in Home Assistant** – runs an `asyncio` MQTT 3.1.1 server directly inside the integration (no external broker needed).
- **Two operating modes (switchable in UI options):**
  - `tee` – relays traffic bidirectionally between battery and Dyness cloud (`euiot.dyness.com:1883`) while decoding locally (automatic local ACK fallback if cloud is unreachable).
  - `offline` – terminates MQTT locally with **zero internet / cloud traffic**.
- **Cloud -> Battery filter (`tee` mode):**
  - `log` – passes all packets and logs every `CLOUD_TX` topic & payload preview (recommended for initial inspection).
  - `allowlist` – passes only MQTT protocol ACKs (`CONNACK`/`SUBACK`/`PUBACK`/`PINGRESP`) and drops all `PUBLISH` commands / OTA triggers (sending `PUBACK` for QoS 1 so the cloud stops retrying).
- **All sensors exposed natively per device:**
  - **Per Battery (`Master` / `Slave`, keyed by real serial number from `94H`):** SoC, power, current, pack voltage, status, cycles, remaining/total Ah & kWh, min/max/spread cell voltage, **all 16 individual cell voltages**, BMS/PCB temperature, all 4 cell temperature probes (+ min/max), alarm status, **BMS status flags** (`0x0e80`/`0x0e00`/`0x0e60`), **`Heating active` binary sensor**, firmware version, BMS serial number, role.
  - **System (`65H` / `63H`):** aggregate voltage/current/power, SoC, SoH, module count, max/min cell (+ module/cell index attributes), cell & BMS temperatures, charge/discharge voltage & current limits.
  - **WiFi Dongle (`DAG-ZH-LV-3.3`):** model, firmware, hardware version, `acqCycle`, SSID, IP, signal strength, **`Heating mode` selector** (`Default` / `Performance` / `Custom`), **all 4 Time-of-Use heating schedule sensors & switches (`Heating schedule 1`–`4`)**, and read-only diagnostic poll buttons (`0x010D` heating config / `0x010C`).
  - **Local Proxy Diagnostics:** connected clients, packets received, blocked cloud packets, last packet timestamp, last cloud TX topic, last blocked cloud TX topic, **last battery reply topic**.
- **Local Heating Control (works in `allowlist` & `offline` mode!):**
  - **Auto-reads `0x010D`** ~2 s after a dongle connects so `Heating mode` and all 4 Time-of-Use heating schedules populate automatically on startup.
  - Toggle individual periods directly with **`Heating schedule 1`–`4` switches** (preserving the other 3 slots untouched) and view each slot's summary + structured attributes (`enabled`, `start_time`, `end_time`, `temp_on_c`, `temp_off_c`, `weekdays_mask`, `weekdays`).
  - Switch between `Default`, `Performance` (`18 °C → 22 °C`), and `Custom` (time window, `10–20 °C` on / `15–25 °C` off, hysteresis ≥ 5 °C) via the **`Heating mode`** select entity or the `dyness_powerbrick_local.set_heating` service (pass optional `slot: 1..4` and `enabled` to update a single slot).
  - Read back the stored schedule directly from the battery via **`Read heating config (0x010D)`** (`op=0x03`, 32-byte reply with CRC-16/XMODEM verification).
  - *Tip:* Dyness internal heating pads draw power behind the BMS shunt (invisible to inverters like Deye); combine `(-inverter_battery_power) - dyness_system_power` as a template sensor to see real internal heating power.
- **Zero credentials leaked:** `CONNECT` usernames/passwords are never logged or exposed.
- **Full EN + DE translations**, including all 16 cell voltages and cell temperature probes.

---

## Installation (HACS)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=L1brTy&repository=dyness-powerbrick-local&category=integration)

1. Click the button above (or open **HACS → Integrations → ⋮ → Custom repositories** and add `https://github.com/L1brTy/dyness-powerbrick-local` with category **Integration**).
2. Install **Dyness PowerBrick Local** and restart Home Assistant.
3. Go to **Settings → Devices & Services → Add Integration → Dyness PowerBrick Local**.
4. Pick your settings:
   - **Listen port:** `1885` *(default – avoids colliding with the Mosquitto add-on on `1883`/`1884`; use `1883` if nothing else binds it)*
   - **Proxy mode:** `tee` *(or `offline`)*
   - **Cloud filter mode:** `log` first to inspect cloud traffic, then switch to `allowlist`
   - **Strict checksum:** `false` *(default; some slave `42H` frames have been observed with minor checksum mismatches while `lenid` and values are valid)*

---

## Network Redirect (UniFi Dream Machine Pro Example)

The dongle connects to `euiot.dyness.com:1883` (cannot be changed on the dongle itself). Redirect it cleanly in your router:

1. **DNS Rewrite** (`Settings → Policy Table → Create New Policy → DNS`):
   - Type **`Host (A)`**: `euiot.dyness.com` → `<HA-IP>`
2. **DNAT Rule** (needed if Mosquitto occupies port `1883` on HA):
   - **Source IP:** `<DYNESS-DONGLE-IP>` *(only redirect the battery – other MQTT clients remain untouched!)*
   - **Destination:** `<HA-IP>`, TCP Port **`1883`**
   - **Translate to:** `<HA-IP>`, TCP Port **`1885`**
   - *Note:* If battery and Home Assistant are in **different VLANs**, DNAT works directly without extra rules. If both share the **same subnet**, also enable **Masquerade/SNAT** on the rule to avoid asymmetric routing.
3. **Firewall Hardening (blocks HTTPS OTA downloads!):**
   - For `<DYNESS-DONGLE-IP>`, **ALLOW** only:
     - `<HA-IP>:1885` (TCP)
     - Gateway `UDP/53` (DNS)
     - `UDP/123` (NTP)
   - **BLOCK** all other outbound internet traffic (prevents firmware downloads over HTTP/HTTPS `80`/`443`).
4. **Reconnect** the battery WiFi client in UniFi so it refreshes DNS.

*(If you have no Mosquitto on HA and set `listen_port` to `1883`, you can skip step 2.)*

---

## Kurz-Anleitung (Deutsch)

1. Auf den **Open in HACS**-Button oben klicken (oder `https://github.com/L1brTy/dyness-powerbrick-local` manuell in **HACS → Integrationen → ⋮ → Benutzerdefinierte Repositories** als **Integration** hinzufügen), **Dyness PowerBrick Local** installieren und Home Assistant neu starten.
2. Integration hinzufügen – Standard-Port ist **`1885`** (weicht Mosquitto auf `1883`/`1884` aus).
3. In der **UniFi Dream Machine Pro**:
   - **DNS-Rewrite (`Host A`):** `euiot.dyness.com` → `<HA-IP>`
   - **DNAT-Regel:** *nur* Quelle `<Dyness-IP>`, Ziel `<HA-IP>:1883/TCP` → umleiten auf `<HA-IP>:1885/TCP` *(im selben Subnetz zusätzlich Masquerade/SNAT aktivieren)*
   - **Firewall für `<Dyness-IP>`:** Nur `<HA-IP>:1885/TCP`, `UDP/53` (Gateway) und `UDP/123` (NTP) erlauben, restliches Internet sperren (blockiert zuverlässig Firmware-Downloads über Port `80`/`443`).
4. Dyness-Client kurz in UniFi **reconnecten**.
5. Erst mit `proxy_mode: tee` + `cloud_filter_mode: log` prüfen, ob `CLOUD_TX`-Befehle kommen – danach auf **`allowlist`** (oder **`offline`**) umschalten.

---

## Observed Protocol Summary (`DAG-ZH-LV-3.3`)

- **Transport:** Plaintext MQTT 3.1.1 over TCP `1883` (`euiot.dyness.com`, Alibaba Cloud EU Frankfurt `8.211.25.186` / `47.254.174.207`).
- **Topics (Battery → Cloud):**
  - `/dyness/keepalive/<dongleSn>` – JSON `PINGREQ` keepalive
  - `/dyness/dongle/<dongleSn>` – JSON metadata (`model`, `firmwareVer`, `hardwareVer`, `acqCycle`, `WiFi`)
  - `/dyness/data/<dongleSn>` – JSON with `dataMap` containing `~...<CHKSUM>\r` ASCII frames (note: BL602 firmware emits raw `0x0D` CR bytes inside JSON strings; parsed with `strict=False`):
    - `62H` / `63H` / `65H` (`ADR=01`): system alarm flags, charge/discharge limits, aggregate metrics
    - `42H` / `44H` / `93H` / `94H` / `96H` (`ADR=02` Master, `ADR>=03` Slaves): 16 cell voltages (`mV`), 5 temperatures (`(raw-2731)/10 °C`; index `0` = BMS/PCB temp, `1..4` = cell probes), current (`int16 / 100 A`), pack voltage (`mV`), cycles, 24-bit remaining/total capacity (`mAh`), alarms & status flags (`0x0e80` charging, `0x0e00` idle, `0x0e60` discharging + heating), BMS SN, battery SN, firmware version.
  - `/dyness/read/result/<dongleSn>` – JSON reply (`"result"` field) for `A00A...D00D` register queries.
- **Topics (Cloud / Local → Battery):**
  - `/dyness/ctrl/<dongleSn>` – binary hex control frames (`A00A <REG> 02 <LEN> <DATA> <CRC16-XMODEM> D00D`); register `0x010D` writes the 4 heating schedule slots (37 B payload: `0x04` + 4 × 9 B).
  - `/dyness/read/<dongleSn>` – read-only register queries (`op=0x01`, e.g. `0x010D` returns 32 B `op=0x03` heating schedule, `0x010C` returns 13 B static config fields).
  - `/dyness/dongle/set/<dongleSn>` – dongle JSON config (timezone/clock sync).
  - `/dyness/ca/<dongleSn>` – Dyness cloud pushes an `EMQX-CA` X.509 certificate (blocked when `allowlist` or `offline` is active).

## Services

- `dyness_powerbrick_local.set_heating` – set `default`, `performance`, or `custom` heating schedule locally (`0x010D`); pass optional `slot` (`1`–`4`) and `enabled` with `mode: custom` to edit one Time-of-Use slot without overwriting the others.
- `dyness_powerbrick_local.read_register` – send a safe read-only register query (default `010D`).
- `dyness_powerbrick_local.test_acq_cycle` – experimental `/dyness/dongle/set/<sn>` `acqCycle` test (`top_level`, `top_level_int`, `config`, `config_int`).

## Development & Tests

```bash
python -m unittest discover -s tests -v
```
