/* Minimal CLAP 1.x test plugin for pluginconverter's macOS CI probe round-trip.
 * It exports clap_entry, one descriptor and a clap.state extension that stores
 * the loaded state bytes and returns them unchanged on save. C99, no deps.
 */
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>

typedef struct {
    uint32_t major;
    uint32_t minor;
    uint32_t revision;
} clap_version_t;

typedef struct clap_istream clap_istream_t;
struct clap_istream {
    void *ctx;
    int64_t (*read)(const clap_istream_t *stream, void *buffer, uint64_t size);
};

typedef struct clap_ostream clap_ostream_t;
struct clap_ostream {
    void *ctx;
    int64_t (*write)(const clap_ostream_t *stream, const void *buffer, uint64_t size);
};

typedef struct clap_plugin clap_plugin_t;
typedef struct clap_plugin_state clap_plugin_state_t;

struct clap_plugin_state {
    bool (*save)(const clap_plugin_t *plugin, const clap_ostream_t *stream);
    bool (*load)(const clap_plugin_t *plugin, const clap_istream_t *stream);
};

typedef struct {
    clap_version_t clap_version;
    const char *id;
    const char *name;
    const char *vendor;
    const char *url;
    const char *manual_url;
    const char *support_url;
    const char *version;
    const char *description;
    const char *const *features;
} clap_plugin_descriptor_t;

struct clap_plugin {
    const clap_plugin_descriptor_t *desc;
    void *plugin_data;
    bool (*init)(const clap_plugin_t *plugin);
    void (*destroy)(const clap_plugin_t *plugin);
    bool (*activate)(const clap_plugin_t *plugin, double sample_rate, uint32_t min_frames, uint32_t max_frames);
    void (*deactivate)(const clap_plugin_t *plugin);
    bool (*start_processing)(const clap_plugin_t *plugin);
    void (*stop_processing)(const clap_plugin_t *plugin);
    void (*reset)(const clap_plugin_t *plugin);
    int32_t (*process)(const clap_plugin_t *plugin, const void *process);
    const void *(*get_extension)(const clap_plugin_t *plugin, const char *extension_id);
    void (*on_main_thread)(const clap_plugin_t *plugin);
};

/* Keep this fixture's plugin record aligned with CLAP's public ABI. */
typedef char clap_plugin_desc_must_be_first[(offsetof(clap_plugin_t, desc) == 0) ? 1 : -1];
typedef char clap_plugin_data_must_follow_desc[(offsetof(clap_plugin_t, plugin_data) == sizeof(void *)) ? 1 : -1];
typedef char clap_plugin_init_must_follow_data[(offsetof(clap_plugin_t, init) == 2 * sizeof(void *)) ? 1 : -1];

typedef struct clap_host clap_host_t;
struct clap_host {
    clap_version_t clap_version;
    void *host_data;
    const char *name;
    const char *vendor;
    const char *url;
    const char *version;
    const void *(*get_extension)(const clap_host_t *host, const char *extension_id);
    void (*request_restart)(const clap_host_t *host);
    void (*request_process)(const clap_host_t *host);
    void (*request_callback)(const clap_host_t *host);
};

typedef struct clap_plugin_factory clap_plugin_factory_t;
struct clap_plugin_factory {
    uint32_t (*get_plugin_count)(const clap_plugin_factory_t *factory);
    const clap_plugin_descriptor_t *(*get_plugin_descriptor)(const clap_plugin_factory_t *factory, uint32_t index);
    const clap_plugin_t *(*create_plugin)(const clap_plugin_factory_t *factory, const clap_host_t *host,
                                          const char *plugin_id);
};

typedef struct clap_plugin_entry clap_plugin_entry_t;
struct clap_plugin_entry {
    clap_version_t clap_version;
    bool (*init)(const char *plugin_path);
    void (*deinit)(void);
    const void *(*get_factory)(const char *factory_id);
};

#define FIXTURE_ID "com.pluginconverter.fixture"
#define FIXTURE_STATE_MAX 4096

static unsigned char fixture_state[FIXTURE_STATE_MAX];
static size_t fixture_state_length = 0;

static bool plugin_init(const clap_plugin_t *plugin) { (void)plugin; return true; }
static void plugin_destroy(const clap_plugin_t *plugin) { (void)plugin; }
static bool plugin_activate(const clap_plugin_t *plugin, double rate, uint32_t min_frames, uint32_t max_frames) {
    (void)plugin; (void)rate; (void)min_frames; (void)max_frames;
    return true;
}
static bool plugin_true(const clap_plugin_t *plugin) { (void)plugin; return true; }
static void plugin_noop(const clap_plugin_t *plugin) { (void)plugin; }
static int32_t plugin_process(const clap_plugin_t *plugin, const void *process) {
    (void)plugin; (void)process;
    return 0;
}

static bool state_load(const clap_plugin_t *plugin, const clap_istream_t *stream) {
    (void)plugin;
    unsigned char temporary[FIXTURE_STATE_MAX];
    size_t total = 0;
    while (total < FIXTURE_STATE_MAX) {
        int64_t count = stream->read(stream, temporary + total, (uint64_t)(FIXTURE_STATE_MAX - total));
        if (count < 0) return false;
        if (count == 0) break;
        total += (size_t)count;
    }
    memcpy(fixture_state, temporary, total);
    fixture_state_length = total;
    return true;
}

static bool state_save(const clap_plugin_t *plugin, const clap_ostream_t *stream) {
    (void)plugin;
    if (!fixture_state_length) return true;
    int64_t written = stream->write(stream, fixture_state, (uint64_t)fixture_state_length);
    return written >= 0 && (size_t)written == fixture_state_length;
}

static const clap_plugin_state_t fixture_state_extension = {state_save, state_load};

static const void *plugin_get_extension(const clap_plugin_t *plugin, const char *extension_id) {
    (void)plugin;
    if (extension_id && strcmp(extension_id, "clap.state") == 0) return &fixture_state_extension;
    return NULL;
}

static const clap_plugin_descriptor_t fixture_descriptor = {
    {1, 2, 0},
    FIXTURE_ID,
    "PC Fixture",
    "pluginconverter",
    "https://github.com/qo-on/pluginconverter",
    NULL,
    NULL,
    "1.0.0",
    "Synthetic CLAP fixture for pluginconverter tests",
    NULL,
};

static const clap_plugin_t fixture_plugin = {
    &fixture_descriptor,
    NULL,
    plugin_init,
    plugin_destroy,
    plugin_activate,
    plugin_noop,
    plugin_true,
    plugin_noop,
    plugin_noop,
    plugin_process,
    plugin_get_extension,
    plugin_noop,
};

static uint32_t factory_count(const clap_plugin_factory_t *factory) {
    (void)factory;
    return 1;
}

static const clap_plugin_descriptor_t *factory_descriptor(const clap_plugin_factory_t *factory, uint32_t index) {
    (void)factory;
    return index == 0 ? &fixture_descriptor : NULL;
}

static const clap_plugin_t *factory_create(const clap_plugin_factory_t *factory, const clap_host_t *host,
                                           const char *plugin_id) {
    (void)factory;
    (void)host;
    if (!plugin_id || strcmp(plugin_id, FIXTURE_ID) != 0) return NULL;
    return &fixture_plugin;
}

static const clap_plugin_factory_t fixture_factory = {factory_count, factory_descriptor, factory_create};

static bool entry_init(const char *plugin_path) {
    (void)plugin_path;
    return true;
}

static void entry_deinit(void) {}

static const void *entry_get_factory(const char *factory_id) {
    if (factory_id && strcmp(factory_id, "clap.plugin-factory") == 0) return &fixture_factory;
    return NULL;
}

__attribute__((visibility("default")))
const clap_plugin_entry_t clap_entry = {
    {1, 2, 0},
    entry_init,
    entry_deinit,
    entry_get_factory,
};
