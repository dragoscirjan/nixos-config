# Development output, not a host module. Consume package exports only, never services/activation.
{ pkgs, launcher, nixpkgsRevision }:

let
  inherit (pkgs) lib;
  system = pkgs.stdenv.hostPlatform.system;
  isDarwin = pkgs.stdenv.hostPlatform.isDarwin;
  isLinux = pkgs.stdenv.hostPlatform.isLinux;

  basicPackages = (import ../app/ai-llm-basic.nix {
    inherit pkgs lib;
    config = { };
    isHomeManager = true;
  }).home.packages;
  guiPackages = (import ../app/ai-llm.nix {
    inherit pkgs;
    isHomeManager = true;
  }).home.packages;
  selectedProviders = builtins.filter
    (package: builtins.elem (lib.getName package) [ "llama-cpp" "ollama" ])
    basicPackages;
  providerPackages = map
    (package:
      if isLinux && lib.getName package == "llama-cpp"
      then package.override { vulkanSupport = true; } else package)
    selectedProviders;
  llamaCpp = lib.findFirst (package: lib.getName package == "llama-cpp")
    (throw "The basic AI template must provide llama-cpp")
    providerPackages;
  # mlx-vlm is currently marked broken upstream in nixpkgs; keep mlx-lm in the qualification shell.
  python = if isDarwin then pkgs.python3.withPackages (ps: [ ps.mlx-lm ]) else pkgs.python3;
  clientTools = [ pkgs.curl pkgs.jq pkgs.git ];
  tools = clientTools ++ [ python ];
  mlxMetalBuildFlag =
    let
      flag = lib.findFirst (lib.hasPrefix "-DMLX_BUILD_METAL:BOOL=") null
        (lib.splitString " " pkgs.python3Packages.mlx.env.CMAKE_ARGS);
      # CMAKE_ARGS also contains source derivation paths; this scalar flag is not a path.
    in
    if flag == null then null else builtins.unsafeDiscardStringContext flag;

  describe = attribute: package: included: {
    inherit attribute included;
    name = lib.getName package;
    inherit (package) version;
    platformSupported = lib.meta.availableOn pkgs.stdenv.hostPlatform package;
    licenses = map
      (license: if builtins.isString license then license else license.spdxId or license.shortName or "unspecified")
      (lib.toList (package.meta.license or [ ]));
    source = "locked-nixpkgs";
  };
  inventory = {
    schemaVersion = 1;
    inherit system nixpkgsRevision;
    launcher = (describe "packages.${system}.llamactl-qualification" launcher true) // {
      source = launcher.upstream.provenance;
      inherit (launcher) upstream;
      role = "candidate; framework selection remains T03";
    };
    # withPackages builds an environment wrapper; report the actual pinned interpreter.
    tools = map (package: describe (lib.getName package) package true) (clientTools ++ [ pkgs.python3 ]);
    existingAiPackages = map
      (package: describe (lib.getName package) package
        (builtins.elem (lib.getName package) [ "llama-cpp" "ollama" ]))
      (basicPackages ++ guiPackages);
    llamaCpp = {
      inherit (llamaCpp) version;
      requestedBackend = if isLinux then "vulkan" else "metal";
      vulkanBuild = builtins.elem "-DGGML_VULKAN:BOOL=TRUE" llamaCpp.cmakeFlags;
      metalBuild = builtins.elem "-DGGML_METAL:BOOL=TRUE" llamaCpp.cmakeFlags;
      hipBuild = builtins.elem "-DGGML_HIP:BOOL=TRUE" llamaCpp.cmakeFlags;
      cudaBuild = builtins.elem "-DGGML_CUDA:BOOL=TRUE" llamaCpp.cmakeFlags;
      driver = "existing host graphics runtime; no driver installation or configuration";
      nativeStatus =
        if isLinux then "not-tested; select the discrete GPU after --list-devices"
        else "not-tested; native Metal verification requires the Mac";
    };
    linuxGpuModels = if isLinux then import ../../../local-llm/linux-gpu-models.nix else { };
    mlxPackages = map
      (name: describe "python3Packages.${name}" pkgs.python3Packages.${name} isDarwin)
      [ "mlx" "mlx-lm" ];
    mlxAcceleration = {
      buildFlag = mlxMetalBuildFlag;
      metalBuild = if mlxMetalBuildFlag == "-DMLX_BUILD_METAL:BOOL=FALSE" then "disabled" else "unqualified";
      evidence = "pkgs/development/python-modules/mlx/default.nix at the recorded nixpkgs revision";
      qualification = "Metal requires separately reviewed packaging or external-runtime approval; this shell does not provide a qualified Metal-enabled MLX runtime.";
    };
    externalPrerequisites = [
      {
        name = "Metal-enabled MLX runtime";
        status = "reviewed-packaging-or-external-runtime-approval-required";
        reason = "The locked MLX package disables Metal; its presence in the Mac shell does not enable Apple GPU qualification.";
      }
      {
        name = "LM Studio embedded engines";
        status = "inventory-before-use";
        reason = "App package availability does not identify its selected GGUF/MLX engine; GUI app is excluded from this shell.";
      }
      {
        name = "llmster";
        status = "external-runtime-approval-required";
        reason = "Not in the locked package set; select and inventory an approved headless runtime before live qualification.";
      }
      {
        name = "oMLX";
        status = "external-runtime-approval-required";
        reason = "Not in the locked package set; research source support is not an installed or certified runtime.";
      }
      {
        name = "attached OpenAI-compatible provider";
        status = "inventory-before-attachment";
        reason = "Record the actual provider/engine/model and explicit ownership before using an existing endpoint.";
      }
      {
        name = "target and draft weights";
        status = "not-provisioned";
        reason = "Acquisition, disk budget, licenses and live model tests require separate approval.";
      }
      {
        name = "controller/adapters";
        status = "not-implemented";
        reason = "Implementation follows the T03 architecture decision; client tools do not choose an implementation language.";
      }
    ];
    entrypoint = {
      startsServices = false;
      downloadsModels = false;
      overridesModelStores = false;
      installsGuiApplications = false;
      note = "This shell is not a sandbox or the production controller; manually running a tool still needs its approved scope/configuration.";
    };
  };
  shell = pkgs.mkShellNoCC {
    name = "local-llm-qualification";
    packages = tools ++ providerPackages ++ [ launcher ];
    LOCAL_LLM_QUALIFICATION = "1";
    LOCAL_LLM_QUALIFICATION_INVENTORY = builtins.toFile
      "local-llm-qualification-inventory.json"
      (builtins.toJSON inventory);
  };
  contractTests = import ../../../local-llm/tests/qualification.nix {
    inherit pkgs launcher inventory shell;
  };
  negativeTests = import ../../../local-llm/tests/qualification-negative.nix {
    inherit pkgs launcher inventory shell;
  };
  tests = contractTests // {
    passed = contractTests.passed && negativeTests.passed;
    rejectedCases = negativeTests.cases;
  };
in
{
  inherit launcher shell inventory tests;
  check = assert tests.passed; pkgs.runCommand "local-llm-qualification-contract" { } ''
    touch "$out"
  '';
}
