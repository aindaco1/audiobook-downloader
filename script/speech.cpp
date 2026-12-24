// One CPU-only Whisper context per isolated BookEngine speech worker.
// Only mono PCM reaches the model. No path, transcript or sample is logged.
#include "whisper.h"
#include <cmath>
#include <memory>
#include <vector>

static whisper_context *load(const char *model) {
    auto params = whisper_context_default_params();
    params.use_gpu = false;
    return whisper_init_from_file_with_params(model, params);
}

extern "C" const char *recognize(const char *model, const float *samples, int count,
                                const char *language, int limit) {
    static std::unique_ptr<whisper_context, decltype(&whisper_free)> context(load(model), whisper_free);
    auto *ctx = context.get();
    if (!ctx || count <= 0 || count > 30 * WHISPER_SAMPLE_RATE) return nullptr;
    constexpr int threads = 4;
    if (!language) {
        std::vector<float> scores(whisper_lang_max_id() + 1);
        if (whisper_pcm_to_mel(ctx, samples, count, threads)) return nullptr;
        int lang = whisper_lang_auto_detect(ctx, 0, threads, scores.data());
        if (lang < 0) return nullptr;
        return scores[lang] >= .95f ? whisper_lang_str(lang) : "";
    }

    auto options = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    options.language = language;
    options.n_threads = threads;
    options.no_context = options.no_timestamps = options.single_segment = true;
    options.print_progress = options.print_realtime = options.print_timestamps = false;
    options.max_tokens = limit;
    options.greedy.best_of = 1;
    options.temperature_inc = 0;
    if (whisper_full(ctx, options, samples, count)) return nullptr;
    if (whisper_full_n_segments(ctx) != 1 || whisper_full_get_segment_no_speech_prob(ctx, 0) >= .5f)
        return "";
    int n = whisper_full_n_tokens(ctx, 0);
    float score = 0;
    for (int i = 0; i < n; ++i) score += whisper_full_get_token_data(ctx, 0, i).plog;
    return n && score / n >= -.8f ? whisper_full_get_segment_text(ctx, 0) : "";
}
