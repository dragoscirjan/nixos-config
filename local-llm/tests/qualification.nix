# Pure evaluation tests: do not fetch/run the launcher or any inference engine.
{ pkgs, launcher, inventory, shell }:

let
  inherit (pkgs) lib;
  basic = (import ../../modules/templates/app/ai-llm-basic.nix {
    inherit pkgs lib;
    config = { };
    isHomeManager = true;
  }).home.packages;
  gui = (import ../../modules/templates/app/ai-llm.nix {
    inherit pkgs;
    isHomeManager = true;
  }).home.packages;
  inputs = shell.nativeBuildInputs;
  inputNames = map lib.getName inputs;
  # mkShell may select a package's dev output; derivation identity still proves reuse.
  inputDerivations = map (package: package.drvPath) inputs;
  expectedProviders = map
    (package:
      if pkgs.stdenv.hostPlatform.isLinux && lib.getName package == "llama-cpp"
      then package.override { vulkanSupport = true; } else package)
    (builtins.filter
      (package: builtins.elem (lib.getName package) [ "llama-cpp" "ollama" ])
      basic);
  llamaInput = lib.findFirst (package: lib.getName package == "llama-cpp")
    (throw "llama-cpp missing from the qualification shell")
    inputs;
  expectedHashes = {
    x86_64-linux = "sha256-Oia/fye22kunu76bguMsDGnFJBN/RBy0IPzobJFtlk0=";
    aarch64-darwin = "sha256-DFX9BLousHe1CbJ8Vt2kF7+rDmdm6LaBHBijqWPri7s=";
  };
  assertions = {
    inventory-schema = inventory.schemaVersion == 1;
    inventory-serializable =
      let json = builtins.toJSON inventory;
      in builtins.isString json && !(builtins.hasContext json);
    locked-input = builtins.match "[0-9a-f]{40}" inventory.nixpkgsRevision != null;
    platform = inventory.system == pkgs.stdenv.hostPlatform.system;
    candidate-pin = launcher.version == "0.23.1"
      && launcher.upstream.hash == expectedHashes.${inventory.system}
      && launcher.src.outputHash == expectedHashes.${inventory.system}
      && launcher.src.outputHashMode == "flat"
      && launcher.upstream.revision == "aaacae15c42bd6a07534ac9950983e8e128e47c0"
      && inventory.launcher.source == "upstream-release-binary";
    launcher-in-shell = builtins.elem launcher.drvPath inputDerivations;
    provider-reuse = builtins.length expectedProviders == 2
      && lib.all (package: builtins.elem package.drvPath inputDerivations) expectedProviders;
    gpu-backend =
      let
        expected = if pkgs.stdenv.hostPlatform.isLinux then "-DGGML_VULKAN:BOOL=TRUE" else "-DGGML_METAL:BOOL=TRUE";
      in
      builtins.elem expected llamaInput.cmakeFlags
      && inventory.llamaCpp.vulkanBuild == pkgs.stdenv.hostPlatform.isLinux
      && inventory.llamaCpp.metalBuild == pkgs.stdenv.hostPlatform.isDarwin
      && !inventory.llamaCpp.hipBuild && !inventory.llamaCpp.cudaBuild;
    linux-model-selection = builtins.attrNames inventory.linuxGpuModels
      == (if pkgs.stdenv.hostPlatform.isLinux then [ "gemma4-26b-a4b" "qwen3-coder-30b-a3b" ] else [ ]);
    linux-model-pins-and-limits = lib.all
      (model:
        builtins.match "[0-9a-f]{40}" model.revision != null
        && builtins.match "[0-9a-f]{64}" model.sha256 != null
        && lib.hasSuffix ".gguf" model.file && model.sizeBytes > 0
        && !(model ? outPath) && model.selection == "explicit"
        && model.contextTokens == 4096 && model.maxOutputTokens == 512
        && model.parallel == 1 && model.host == "127.0.0.1" && model.port == 8080
        && model.gpuLayers == "all" && model.modalities == [ "text" ])
      (builtins.attrValues inventory.linuxGpuModels);
    inventory-reuses-ai-templates = map (package: package.name) inventory.existingAiPackages
      == map lib.getName (basic ++ gui);
    client-tools = lib.all (name: builtins.elem name inputNames) [ "curl" "jq" "git" "python3" ];
    no-gui-or-unrelated-engines = lib.all
      (name: !(builtins.elem name inputNames)) [ "lmstudio" "koboldcpp" "whisper-cpp" ];
    no-automatic-start = (shell.shellHook or "") == "" && !inventory.entrypoint.startsServices;
    no-model-download = !inventory.entrypoint.downloadsModels;
    no-store-overrides = !(shell ? OLLAMA_MODELS) && !(shell ? LLAMA_CACHE)
      && !inventory.entrypoint.overridesModelStores;
    no-gui-install = !inventory.entrypoint.installsGuiApplications;
    mlx-platform-scope = lib.all
      (package: package.included == pkgs.stdenv.hostPlatform.isDarwin)
      inventory.mlxPackages
    && inventory.mlxAcceleration.buildFlag == "-DMLX_BUILD_METAL:BOOL=FALSE"
    && inventory.mlxAcceleration.metalBuild == "disabled";
    inventory-file = shell ? LOCAL_LLM_QUALIFICATION_INVENTORY
      && builtins.isString shell.LOCAL_LLM_QUALIFICATION_INVENTORY;
    external-gates = builtins.length inventory.externalPrerequisites == 7
      && lib.all (item: item ? status && item ? reason) inventory.externalPrerequisites;
  };
  failures = lib.attrNames (lib.filterAttrs (_: passed: !passed) assertions);
in
assert lib.assertMsg (failures == [ ])
  "Qualification contract failed: ${lib.concatStringsSep ", " failures}";
{
  passed = true;
  inherit (inventory) system;
  cases = builtins.attrNames assertions;
}
