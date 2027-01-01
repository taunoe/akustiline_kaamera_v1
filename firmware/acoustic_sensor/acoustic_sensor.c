#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "hardware/clocks.h"
#include "hardware/dma.h"
#include "hardware/irq.h"
#include "hardware/pio.h"
#include "hardware/sync.h"
#include "pico/multicore.h"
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
#define DMA_BLOCK_WORDS (DMA_RING_WORDS / 2)
#define DMA_BLOCK_LOG2_BYTES 14
#define OUTPUT_QUEUE_FRAMES 256
#define OUTPUT_QUEUE_MASK (OUTPUT_QUEUE_FRAMES - 1)
#define PACKET_SIZE (6 + MIC_COUNT * sizeof(int16_t))
#define USB_BATCH_FRAMES 10
#define FIR_TAPS 47
#define FIR_Q15_SCALE 32768
#define FIR_HISTORY_MASK 63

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
static volatile uint32_t dma_completed_blocks;
static uint8_t output_queue[OUTPUT_QUEUE_FRAMES][PACKET_SIZE];
static volatile uint32_t output_write_index;
static volatile uint32_t output_read_index;
static int32_t sample_history[MIC_COUNT][FIR_HISTORY_MASK + 1];
static uint32_t capture_block[DMA_BLOCK_WORDS];

static const int16_t fir_coefficients[FIR_TAPS] = {
    29, 39, 18, -31, -80, -75, 18, 155, 211, 74, -218, -441,
    -329, 171, 742, 847, 156, -1048, -1851, -1214, 1277, 4942,
    8223, 9538, 8223, 4942, 1277, -1214, -1851, -1048, 156, 847,
    742, 171, -329, -441, -218, 74, 211, 155, 18, -75, -80, -31,
    18, 39, 29,
};

_Static_assert((OUTPUT_QUEUE_FRAMES & OUTPUT_QUEUE_MASK) == 0,
               "output queue size must be a power of two");
_Static_assert(DMA_BLOCK_WORDS * sizeof(uint32_t) == (1u << DMA_BLOCK_LOG2_BYTES),
               "DMA block size must match the configured address wrap");

static void __isr dma_irq_handler(void) {
    const uint32_t pending = dma_hw->ints0;
    for (uint i = 0; i < 2; ++i) {
        const uint channel = dma_channels[i];
        const uint32_t mask = 1u << channel;
        if (pending & mask) {
            dma_hw->ints0 = mask;
            dma_channel_set_trans_count(channel, DMA_BLOCK_WORDS, false);
            ++dma_completed_blocks;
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
        channel_config_set_ring(&config, true, DMA_BLOCK_LOG2_BYTES);
        channel_config_set_chain_to(&config, next_channel);
        dma_channel_configure(
            channel,
            &config,
            &dma_ring[i * DMA_BLOCK_WORDS],
            &pio->rxf[sm],
            DMA_BLOCK_WORDS,
            false
        );
        dma_channel_set_irq0_enabled(channel, true);
    }

    irq_set_exclusive_handler(DMA_IRQ_0, dma_irq_handler);
    irq_set_enabled(DMA_IRQ_0, true);
    dma_start_channel_mask(1u << dma_channels[0]);
}

static void decode_half(const uint32_t *half_words, int32_t samples[8]) {
    uint32_t values[8] = {0};

    for (uint bit = 1; bit <= 24; ++bit) {
        const uint32_t word = half_words[bit / 4];
        const uint byte = (word >> (8 * (bit % 4))) & 0xffu;
        for (uint lane = 0; lane < 8; ++lane) {
            values[lane] = (values[lane] << 1) | ((byte >> lane) & 1u);
        }
    }

    for (uint lane = 0; lane < 8; ++lane) {
        const uint32_t sample = values[lane];
        samples[lane] = (sample & 0x800000u)
                            ? (int32_t)(sample & 0x7fffffu) - 0x800000
                            : (int32_t)sample;
    }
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

static void skip_capture_blocks(
    uint32_t blocks,
    uint32_t *sequence,
    uint *decimation_phase,
    uint *history_position,
    uint *history_frames,
    int32_t history[MIC_COUNT][FIR_HISTORY_MASK + 1]
) {
    if (blocks == 0) {
        return;
    }

    const uint32_t skipped_capture_frames =
        blocks * (DMA_BLOCK_WORDS / WORDS_PER_FRAME);
    const uint32_t skipped_outputs =
        (*decimation_phase + skipped_capture_frames) / DECIMATION_FACTOR;
    *sequence += skipped_outputs;
    *decimation_phase =
        (*decimation_phase + skipped_capture_frames) % DECIMATION_FACTOR;
    *history_frames = 0;
    *history_position = 0;
    memset(history, 0, sizeof(int32_t) * MIC_COUNT * (FIR_HISTORY_MASK + 1));
}

static void queue_output_frame(const int32_t *samples, uint32_t sequence) {
    uint8_t packet[PACKET_SIZE];
    packet[0] = 'A';
    packet[1] = 'C';
    put_u32_le(&packet[2], sequence);

    for (uint mic = 0; mic < MIC_COUNT; ++mic) {
        put_i16_le(&packet[6 + mic * sizeof(int16_t)], (int16_t)(samples[mic] / 256));
    }

    const uint32_t write_index = output_write_index;
    const uint32_t read_index = output_read_index;
    __dmb();
    if (write_index - read_index >= OUTPUT_QUEUE_FRAMES) {
        return;
    }

    memcpy(output_queue[write_index & OUTPUT_QUEUE_MASK], packet, PACKET_SIZE);
    __dmb();
    output_write_index = write_index + 1;
    __sev();
}

static void usb_output_core(void) {
    uint32_t read_index = 0;
    uint8_t batch[USB_BATCH_FRAMES * PACKET_SIZE];

    while (true) {
        if (!stdio_usb_connected()) {
            read_index = output_write_index;
            __dmb();
            output_read_index = read_index;
            sleep_ms(10);
            continue;
        }

        const uint32_t write_index = output_write_index;
        __dmb();
        const uint32_t available = write_index - read_index;
        if (available == 0) {
            __wfe();
            continue;
        }

        const uint32_t frames = available < USB_BATCH_FRAMES
                                    ? available
                                    : USB_BATCH_FRAMES;
        for (uint32_t i = 0; i < frames; ++i) {
            memcpy(
                &batch[i * PACKET_SIZE],
                output_queue[(read_index + i) & OUTPUT_QUEUE_MASK],
                PACKET_SIZE
            );
        }
        stdio_put_string((const char *)batch, frames * PACKET_SIZE, false, false);
        read_index += frames;
        __dmb();
        output_read_index = read_index;
    }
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
    multicore_launch_core1(usb_output_core);

    PIO pio = pio0;
    const uint sm = 0;
    const uint offset = pio_add_program(pio, &i2s_rx8_program);
    init_i2s(pio, sm, offset);
    init_dma(pio, sm);
    pio_sm_set_enabled(pio, sm, true);

    uint32_t sequence = 0;
    uint decimation_phase = 0;
    uint32_t consumed_blocks = 0;
    uint history_position = 0;
    uint history_frames = 0;
    int32_t decoded[2][8];
    int32_t samples[MIC_COUNT];
    uint32_t frame_words[WORDS_PER_FRAME];

    while (true) {
        uint32_t completed_blocks = dma_completed_blocks;
        __dmb();
        uint32_t pending_blocks = completed_blocks - consumed_blocks;
        if (pending_blocks == 0) {
            tight_loop_contents();
            continue;
        }

        if (pending_blocks > 1) {
            skip_capture_blocks(
                pending_blocks - 1,
                &sequence,
                &decimation_phase,
                &history_position,
                &history_frames,
                sample_history
            );
            consumed_blocks += pending_blocks - 1;
        }

        const uint block_index = consumed_blocks & 1u;
        memcpy(
            capture_block,
            &dma_ring[block_index * DMA_BLOCK_WORDS],
            sizeof(capture_block)
        );
        completed_blocks = dma_completed_blocks;
        __dmb();
        if (completed_blocks != consumed_blocks + 1) {
            const uint32_t latest_stable_block = completed_blocks - 1;
            skip_capture_blocks(
                latest_stable_block - consumed_blocks,
                &sequence,
                &decimation_phase,
                &history_position,
                &history_frames,
                sample_history
            );
            consumed_blocks = latest_stable_block;
            continue;
        }
        ++consumed_blocks;

        for (uint block_offset = 0; block_offset < DMA_BLOCK_WORDS;
             block_offset += WORDS_PER_FRAME) {
            memcpy(frame_words, &capture_block[block_offset], sizeof(frame_words));
            decode_half(&frame_words[0], decoded[0]);
            decode_half(&frame_words[8], decoded[1]);

            for (uint mic = 0; mic < MIC_COUNT; ++mic) {
                const microphone_input_t input = microphone_inputs[mic];
                samples[mic] = decoded[input.right ? 1 : 0][input.lane];
            }

            history_position = (history_position + 1) & FIR_HISTORY_MASK;
            for (uint mic = 0; mic < MIC_COUNT; ++mic) {
                sample_history[mic][history_position] = samples[mic];
            }
            if (history_frames < FIR_TAPS) {
                ++history_frames;
            }

            if (++decimation_phase == DECIMATION_FACTOR) {
                decimation_phase = 0;
                if (history_frames == FIR_TAPS) {
                    int32_t filtered[MIC_COUNT];
                    for (uint mic = 0; mic < MIC_COUNT; ++mic) {
                        int64_t accumulator = 0;
                        for (uint tap = 0; tap < FIR_TAPS / 2; ++tap) {
                            const uint first =
                                (history_position - tap) & FIR_HISTORY_MASK;
                            const uint second =
                                (history_position - (FIR_TAPS - 1 - tap))
                                & FIR_HISTORY_MASK;
                            accumulator +=
                                (int64_t)fir_coefficients[tap]
                                * (sample_history[mic][first] + sample_history[mic][second]);
                        }
                        accumulator +=
                            (int64_t)fir_coefficients[FIR_TAPS / 2]
                            * sample_history[mic][(history_position - FIR_TAPS / 2)
                                                  & FIR_HISTORY_MASK];
                        filtered[mic] = (int32_t)(accumulator / FIR_Q15_SCALE);
                    }
                    queue_output_frame(filtered, sequence);
                }
                ++sequence;
            }
        }
    }
}
