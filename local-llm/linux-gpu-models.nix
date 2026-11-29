# Manual Linux qualification inputs only. No fetchers, downloads or automatic model loads.
let
  defaults = {
    modalities = [ "text" ];
    selection = "explicit";
    contextTokens = 4096;
    maxOutputTokens = 512;
    parallel = 1;
    gpuLayers = "all";
    host = "127.0.0.1";
    port = 8080;
    deviceSelection = "choose-the-20-GiB-device-after-list-devices";
  };
in
{
  gemma4-26b-a4b = defaults // {
    model = "google/gemma-4-26B-A4B-it";
    repository = "unsloth/gemma-4-26B-A4B-it-GGUF";
    revision = "c099eb48e663fd284577b04978a94ffccb261841";
    file = "gemma-4-26B-A4B-it-UD-Q4_K_M.gguf";
    quantization = "UD-Q4_K_M";
    sha256 = "f2c28b3dc4776931ac6f879e11f203dec637ea0f14267a86ec8f6165f63f293f";
    sizeBytes = 16947541728;
    license = "Apache-2.0";
  };
  qwen3-coder-30b-a3b = defaults // {
    model = "Qwen/Qwen3-Coder-30B-A3B-Instruct";
    repository = "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF";
    revision = "b17cb02dd882d5b6ab62fc777ad2995f19668350";
    file = "Qwen3-Coder-30B-A3B-Instruct-Q4_K_S.gguf";
    quantization = "Q4_K_S";
    sha256 = "56a7d00783419bcb0ae566253c371bcb3678261bb79881a553539f5679864db4";
    sizeBytes = 17456012448;
    license = "Apache-2.0";
  };
}
