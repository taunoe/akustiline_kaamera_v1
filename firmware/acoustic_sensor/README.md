# RP2350 akustilise anduri püsivara

Püsivara loeb PIO ja DMA abil paralleelselt kaheksat I2S-andmeliini. RP2350
genereerib SCK signaali GP8-l ja WS signaali GP9-l; SD1–SD8 on ühendatud
GPIO-dega GP0–GP7. Salvestussagedus on 48 kHz. Iga kolme järjestikuse
sämpli keskmistamisel saadakse 16 kHz signed 16-bit PCM, mis saadetakse USB
CDC kaudu arvutisse.

## Kompileerimine ja laadimine

Pico SDK keskkonnas käivita hoidla juurkaustast:

```sh
cmake -S firmware/acoustic_sensor -B build -DPICO_BOARD=pico2
cmake --build build
```

Kopeeri `build/acoustic_sensor.uf2` RP2350 boot-režiimi kettale.

## USB andmevorming

USB CDC saadab binaarandmeid, mitte teksti. Iga väljundkaader on 38 baiti:

| Nihe | Suurus | Kirjeldus |
|---|---:|---|
| 0 | 2 | Kaadri marker: ASCII `AC` |
| 2 | 4 | Kaadri järjekorranumber (unsigned, little-endian) |
| 6 | 32 | 16 signed 16-bit sämplit (little-endian) |

Sämplid on järjestuses `M1, M2, ... M16`, vastavalt hoidla juurkausta
mikrofonitabelile. M13 on ühendatud pesaga `SD6-L`.
Järjekorranumber suureneb sagedusel 16 kHz ka siis, kui USB pole ühendatud.
Arvutiprogramm peab avama USB jadapordi ja lugema seda binaarvoona; `AC`
marker ja järjekorranumber võimaldavad leida kaadri alguse ning tuvastada
kadunud kaadreid.
