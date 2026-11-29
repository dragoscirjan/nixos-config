# Development output, not a host module. Consume package exports only, never services/activation.
{ pkgs, launcher, nixpkgsRevision }:

let
  inherit (pkgs) lib;
  system = pkgs.stdenv.hostPlatform.system;
  isDarwin = pkgs.stdenv.hostPlatform.isDarwin;

  basicPackages = (import ../app/ai-llm-basic.nix {
    inherit pkgs lib;
    config = { };
    isHomeManager = true;
  }).home.packages;
  guiPackages = (import ../app/ai-llm.nix {
    inherit pkgs;
    isHomeManager = true;
  }).home.packages;
  providerPackages = builtins.filter
    (package: builtins.elem (lib.getName package) [ "llama-cpp" "ollama" ])
    basicPackages;
  python = if isDarwin then pkgs.python3.withPackages (ps: [ ps.mlx-lm ps.mlx-vlm ]) else pkgs.python3;
  clientTools = [ pkgs.curl pkgs.jq pkgs.git ];
  tools = clientTools ++ [ python ];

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
    mlxPackages = map
      (name: describe "python3Packages.${name}" pkgs.python3Packages.${name} isDarwin)
      [ "mlx" "mlx-lm" "mlx-vlm" ];
    externalPrerequisites = [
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
