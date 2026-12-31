# Acoustic Camera Project

## Electrical schematic of the sensor

![Electrical schematic of the sensor](img/anduri_skeem.png)

- 16 digital MEMS microphones ICS-43434, 24-bit I2S interface
- The microphones are arranged in a sunflower spiral (Vogel's spiral).
- They are distributed evenly across the surface, and no spacing repeats.
- Shared **SCK** (bit clock) and **WS** (frame clock) go to all microphones. The RP2350 acts as the master and generates both.
- The microphones are connected in pairs. In each pair, the LR pin of one microphone is connected to ground (left channel), while the LR pin of the other is connected to the power supply (right channel). Their SD pins are connected together to a single data line. There are 8 data lines (**SD**) in total.

### Sensor BOM

| Item # | Designator | Qty | Manufacturer| Mfg Part #| Description / Value | Vendor Part # | Package/Footprint| Category |
|--------|------------|-----|-------------|-----------|---------------------|---------------|------------------|----------|
| 1 | C1 | 1 | Samsung Electro-Mechanics | CL21B106KOQNNNE  | 10uF | C95841 | C_0805_2012Metric『 』0805 | Unpolarized capacitor |
| 2 | C10, C11, C12, C13, C14, C15, C16, C17, C18, C19, C2, C3, C4, C5, C6, C7, C8, C9 | 18 | Samsung Electro-Mechanics | CL05B104KO5NNNC  | 100nF | C1525 | C_0402_1005Metric『 』0402 | Unpolarized capacitor |
| 3 | C20, C21, C22, C23, C24, C25, C26, C27| 8 | Samsung Electro-Mechanics | CL05A475KP5NRNC  | 4.7 uF | C368809 | C_0402_1005Metric『 』0402 | Unpolarized capacitor |
| 4 | R1, R2, R3, R4, R5, R6, R7, R8| 8 | YAGEO | RC0402FR-0733RL  | R33 | C138002 | R_0402_1005Metric『 』0402 | Resistor |
| 5 | R10, R11, R12, R13, R14, R15, R16, R9 | 8  | YAGEO| RC0402FR-07100KL | 100K | C60491 | R_0402_1005Metric『 』0402| Resistor |
| 6 | U1, U10, U11, U12, U13, U14, U15, U16, U17, U2, U3, U4, U5, U6, U7, U8 | 16   | TDK InvenSense | ICS-43434 | ICS-43434_C5656610 | C5656610 | MIC-SMD_6P-L3.5-W2.7-P0.90-BL『 』LGA-6(3.5x2.7) | ICS-43434_C5656610 |
| 7 | U9 | 1 | TI | SN74LVC244APWR | SN74LVC244APWR | C7668| TSSOP-20_L6.5-W4.4-P0.65-LS6.4-BL『 』TSSOP-20 | SN74LVC244APWR |
| 8 | SCK_OUT_1, SCK_OUT_2, SCK_OUT_3, SCK_OUT_4, WS_OUT_1, WS_OUT_2, WS_OUT_3, WS_OUT_4 | 8 | |  | ~ | | TestPoint_Pad_D1.0mm| test point |
| 9 | 3v3, GND1, SCK1, SD1, SD2, SD3, SD4, SD5, SD6, SD7, SD8, WS1 | 12 | |  | ~ | | TestPoint_Pad_D2.0mm | test point |

### Microphone coordinates

![Mikrofonide asetus](img/mic_array_16_vogel_spiral_layout.svg)

The zero point is at the center of the camera aperture; dimensions are in millimeters, measured to the center of the microphone sound opening. The inner radius is 22 mm, and the outer radius is 80 mm.

Microphone|Designator|x    |y	 |L / R|SD |
--------  |----------|-----|-----|-----|---|
M1	      |U6        | 22,0|  0,0|Right|SD2|
M2	      |U4        |−21,9| 20,0|Right|SD5|
M3	      |U16       |  3,1|−35,5|Left |SD8|
M4	      |U11       | 24,8| 32,4|Right|SD3|
M5	      |U8        |−44,7| −7,9|Right|SD6|
M6	      |U2        | 41,8|−26,6|Right|SD1|
M7	      |U15       |−13,9| 51,6|Right|SD4|
M8	      |U12       |−26,2|−50,6|Left |SD7|
M9	      |U5        | 56,7| 20,7|Left |SD2|
M10	      |U3        |−58,7| 24,2|Left |SD5|
M11	      |U17       | 28,2|−60,3|Right|SD8|
M12	      |U10       | 20,8| 66,3|Left |SD3|
M13	      |U7        |−62,5|−36,2|Left |SD6|
M14	      |U1        | 73,2|−16,1|Left |SD1|
M15	      |U14       |−44,6| 63,4|Left |SD4|
M16	      |U13       |−10,3|−79,3|Right|SD7|

## MCU RP2350

- Capturing via PIO and streaming 16 kHz PCM over USB to a PC running Acoular (https://github.com/acoular/acoular)
- The data lines (SD) must be connected to eight consecutive GPIO pins, because the PIO reads only consecutive pins at a time.

|Pin|GPIO|
|---|----|
|3V3|3V3 |
|GND|GND |
|SD1|GP0 |
|SD2|GP1 |
|SD3|GP2 |
|SD4|GP3 |
|SD5|GP4 |
|SD6|GP5 |
|SD7|GP6 |
|SD8|GP7 |
|SCK|GP8 |
|WS |GP9 |

### Arvutirakendus

`acoustic_viewer/` sisaldab lihtsat GUI-d, mis loeb USB jadapordist
mikrofonide M1–M16 PCM-andmeid ja kuvab viimase sämpli ning RMS-taseme.
Kaamera vaates kasutab see Acoularit akustilise intensiivsuse kaardi kuvamiseks
veebikaamera pildil. Kaardi sügavus on seadistatav tasand, mitte mõõdetud kaugus
heliallikani. Käivitamine ja sõltuvused on kirjeldatud kataloogi README-failis.

### PIO

Üks olekumasin teeb kella ja loeb kõik 8 liini korraga, nii et kõik 16 kanalit on täpselt sünkroonis. Kaader on 64 SCK-takti: 32 vasakule ja 32 paremale mikrofonile.

```assembly
.program i2s_rx8
.side_set 2                  ; bitt 0 = SCK, bitt 1 = WS
.wrap_target
    set x, 30       side 0b00
left_loop:
    in pins, 8      side 0b01   ; SCK tõuseb, loe 8 liini
    jmp x-- left_loop side 0b00
    in pins, 8      side 0b01
    set x, 30       side 0b10   ; WS vahetub langeval frondil
right_loop:
    in pins, 8      side 0b11
    jmp x-- right_loop side 0b10
    in pins, 8      side 0b11
.wrap
```

Sagedus: üks SCK-takt on kaks PIO-tsüklit. 48 kHz jaoks on SCK 3,072 MHz ja PIO-kell 6,144 MHz.
Täisarvuline jagaja: 150 MHz süsteemikellaga tuleb jagaja murdarvuline ja kell väriseb. Sea süsteemikell 153,6 MHz peale (12 MHz × 128 / 5 / 2), siis on jagaja täpselt 25.
Väljalugemine: autopush 32 biti kaupa ja DMA ringpuhvrisse. Kaader on 16 sõna; käivita olekumasin ja DMA koos, et sõna 0 oleks alati kaadri algus.

Andmete lahtiharutamine:
- Iga loetud bait sisaldab ühte bitti kõigilt 8 liinilt; liini k bitt on baidi bitt k.
- Kummaski kaadripooles on esimene takt tühi (I2S-i ühetaktine nihe), seejärel tuleb 24 andmebitti, kõrgeim bitt ees.
- Püsivara võtab 48 kHz sisendist kolme järjestikuse sämpli keskmise ja saadab 16 kHz signed 16-bit PCM-i USB kaudu. Kaadrid sisaldavad `AC` markerit, järjekorranumbrit ja kanaleid M1–M16.

