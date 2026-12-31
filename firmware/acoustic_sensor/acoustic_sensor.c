#include <stdbool.h>
#include <stdint.h>

#include "hardware/clocks.h"
#include "hardware/dma.h"
#include "hardware/irq.h"
#include "hardware/pio.h"
#include "pico/stdio.h"
#include "pico/stdio_usb.h"
#include "pico/stdlib.h"

#include "i2s_rx8.pio.h"

#define DATA_PIN_BASE 0
#define SCK_PIN 8
#define WS_PIN 9

#define MIC_COUNT 16
#define WORDS_PER_FRAME 16
#define CAPTURE_RATE_HZ 48000
#define OUTPUT_RATE_HZ 16000
#define DECIMATION_FACTOR (CAPTURE_RATE_HZ / OUTPUT_RATE_HZ)

#define DMA_RING_WORDS 8192
#define DMA_RING_WORDS_LOG2_BYTES 15
#define DMA_RING_MASK (DMA_RING_WORDS - 1)
#define DMA_TRANSFER_COUNT (0x0fffffffu - (0x0fffffffu % DMA_RING_WORDS))

typedef struct {
    uint8_t lane;
    bool right;
} microphone_input_t;

static const microphone_input_t microphone_inputs[MIC_COUNT] = {
    {1, true},  // M1: SD2-R
    {4, true},  // M2: SD5-R
    {7, false}, // M3: SD8-L
    {2, true},  // M4: SD3-R
    {5, true},  // M5: SD6-R
    {0, true},  // M6: SD1-R
    {3, true},  // M7: SD4-R
    {6, false}, // M8: SD7-L
    {1, false}, // M9: SD2-L
    {4, false}, // M10: SD5-L
    {7, true},  // M11: SD8-R
    {2, false}, // M12: SD3-L
    {5, false}, // M13: SD6-L
    {0, false}, // M14: SD1-L
    {3, false}, // M15: SD4-L
    {6, true},  // M16: SD7-R
};

static uint32_t dma_ring[DMA_RING_WORDS] __attribute__((aligned(32768)));
static uint dma_channels[2];

static void __isr dma_irq_handler(void) {
    const uint32_t pending = dma_hw->ints0;
    for (uint i = 0; i < 2; ++i) {
        const uint channel = dma_channels[i];
        const uint32_t mask = 1u << channel;
        if (pending & mask) {
            dma_hw->ints0 = mask;
            dma_channel_set_trans_count(channel, DMA_TRANSFER_COUNT, false);
        }
    }
}

static void init_dma(PIO pio, uint sm) {
    dma_channels[0] = dma_claim_unused_channel(true);
    dma_channels[1] = dma_claim_unused_channel(true);

    for (uint i = 0; i < 2; ++i) {
        const uint channel = dma_channels[i];
        const uint next_channel = dma_channels[1 - i];
        dma_channel_config config = dma_channel_get_default_config(channel);
        channel_config_set_transfer_data_size(&config, DMA_SIZE_32);
        channel_config_set_read_increment(&config, false);
        channel_config_set_write_increment(&config, true);
        channel_config_set_dreq(&config, pio_get_dreq(pio, sm, false));
        channel_config_set_ring(&config, true, DMA_RING_WORDS_LOG2_BYTES);
        channel_config_set_chain_to(&config, next_channel);
        dma_channel_configure(
            channel,
            &config,
            dma_ring,
            &pio->rxf[sm],
            DMA_TRANSFER_COUNT,
            false
        );
        dma_channel_set_irq0_enabled(channel, true);
    }

    irq_set_exclusive_handler(DMA_IRQ_0, dma_irq_handler);
    irq_set_enabled(DMA_IRQ_0, true);
    dma_start_channel_mask(1u << dma_channels[0]);
}

static uint32_t dma_write_index(void) {
    for (uint i = 0; i < 2; ++i) {
        const uint channel = dma_channels[i];
        if (dma_channel_is_busy(channel)) {
            const uintptr_t write_addr = dma_hw->ch[channel].write_addr;
            return (uint32_t)((write_addr - (uintptr_t)dma_ring) / sizeof(uint32_t))
                   & DMA_RING_MASK;
        }
    }
    return 0;
}

static int32_t decode_sample(const uint32_t *half_words, uint lane) {
    uint32_t sample = 0;

    // I2S leaves the first bit after the WS transition empty.
    for (uint bit = 1; bit <= 24; ++bit) {
        const uint32_t word = half_words[bit / 4];
        const uint byte = (word >> (8 * (bit % 4))) & 0xffu;
        sample = (sample << 1) | ((byte >> lane) & 1u);
    }

    if (sample & 0x800000u) {
        return (int32_t)(sample & 0x7fffffu) - 0x800000;
    }
    return (int32_t)sample;
}

static void put_u32_le(uint8_t *destination, uint32_t value) {
    destination[0] = (uint8_t)value;
    destination[1] = (uint8_t)(value >> 8);
    destination[2] = (uint8_t)(value >> 16);
    destination[3] = (uint8_t)(value >> 24);
}

static void put_i16_le(uint8_t *destination, int16_t value) {
    const uint16_t bits = (uint16_t)value;
    destination[0] = (uint8_t)bits;
    destination[1] = (uint8_t)(bits >> 8);
}

static void send_frame(const int32_t *sum, uint32_t sequence) {
    uint8_t packet[6 + MIC_COUNT * sizeof(int16_t)];
    packet[0] = 'A';
    packet[1] = 'C';
    put_u32_le(&packet[2], sequence);

    for (uint mic = 0; mic < MIC_COUNT; ++mic) {
        const int32_t averaged = sum[mic] / DECIMATION_FACTOR;
        put_i16_le(&packet[6 + mic * sizeof(int16_t)], (int16_t)(averaged / 256));
    }

    stdio_put_string((const char *)packet, sizeof(packet), false, false);
}

static void init_i2s(PIO pio, uint sm, uint offset) {
    for (uint pin = DATA_PIN_BASE; pin < DATA_PIN_BASE + 8; ++pin) {
        pio_gpio_init(pio, pin);
    }
    pio_gpio_init(pio, SCK_PIN);
    pio_gpio_init(pio, WS_PIN);

    pio_sm_config config = i2s_rx8_program_get_default_config(offset);
    sm_config_set_in_pins(&config, DATA_PIN_BASE);
    sm_config_set_sideset_pins(&config, SCK_PIN);
    sm_config_set_in_shift(&config, true, true, 32);
    sm_config_set_fifo_join(&config, PIO_FIFO_JOIN_RX);
    sm_config_set_clkdiv(&config, 25.0f);

    pio_sm_set_consecutive_pindirs(pio, sm, DATA_PIN_BASE, 8, false);
    pio_sm_set_consecutive_pindirs(pio, sm, SCK_PIN, 2, true);
    pio_sm_init(pio, sm, offset, &config);
    pio_sm_clear_fifos(pio, sm);
}

int main(void) {
    if (!set_sys_clock_khz(153600, true)) {
        while (true) {
            tight_loop_contents();
        }
    }

    stdio_init_all();

    PIO pio = pio0;
    const uint sm = 0;
    const uint offset = pio_add_program(pio, &i2s_rx8_program);
    init_i2s(pio, sm, offset);
    init_dma(pio, sm);
    pio_sm_set_enabled(pio, sm, true);

    uint32_t read_index = 0;
    uint32_t sequence = 0;
    uint decimation_phase = 0;
    int32_t sums[MIC_COUNT] = {0};
    uint32_t frame_words[WORDS_PER_FRAME];

    while (true) {
        const uint32_t write_index = dma_write_index();
        const uint32_t available = (write_index - read_index) & DMA_RING_MASK;
        if (available < WORDS_PER_FRAME) {
            tight_loop_contents();
            continue;
        }

        for (uint i = 0; i < WORDS_PER_FRAME; ++i) {
            frame_words[i] = dma_ring[(read_index + i) & DMA_RING_MASK];
        }
        read_index = (read_index + WORDS_PER_FRAME) & DMA_RING_MASK;

        for (uint mic = 0; mic < MIC_COUNT; ++mic) {
            const microphone_input_t input = microphone_inputs[mic];
            const uint32_t *half_words = &frame_words[input.right ? 8 : 0];
            sums[mic] += decode_sample(half_words, input.lane);
        }

        if (++decimation_phase == DECIMATION_FACTOR) {
            if (stdio_usb_connected()) {
                send_frame(sums, sequence);
            }
            ++sequence;
            decimation_phase = 0;
            for (uint mic = 0; mic < MIC_COUNT; ++mic) {
                sums[mic] = 0;
            }
        }
    }
}
