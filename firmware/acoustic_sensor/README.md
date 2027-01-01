# RP2350 akustilise anduri püsivara

Püsivara loeb PIO ja DMA abil paralleelselt kaheksat I2S-andmeliini. RP2350
genereerib SCK signaali GP8-l ja WS signaali GP9-l; SD1–SD8 on ühendatud
GPIO-dega GP0–GP7. Salvestussagedus on 48 kHz. 47-tapiline madalpääsfilter
eemaldab enne sageduse vähendamist osa Nyquisti sagedusest kõrgemast mürast;
seejärel väljastatakse 16 kHz signed 16-bit PCM.

DMA kirjutab vaheldumisi kahte plokki. Põhituum dekodeerib mikrofonid ja
filtreerib heli, teine tuum saadab USB CDC kaudu kümne kaadri kaupa pakette.
Kui töötlemine või USB väljund jääb sisendist maha, jäetakse vanad andmed
vahele ning kaadri järjekorranumber hüppab. Arvutiprogrammi `Missing` loendur
näitab seega kaadrite kadumist. USB CDC ühenduse kiiruse määrab USB, mitte
jadapordi seadistatud baud rate.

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
kadunud kaadreid. Pärast käivitamist ja DMA-ploki vahelejätmist jätab filter
ajutiselt väljundkaadreid saatmata, kuni selle ajalugu on taas täitunud.
