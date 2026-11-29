# Reject unsafe metadata/configuration fixtures without executing their commands.
{ pkgs, launcher, inventory, shell }:

let
  inherit (pkgs) lib;
  rejects = overrides:
    let result = import ./qualification.nix ({ inherit pkgs launcher inventory shell; } // overrides);
    in !(builtins.tryEval result.passed).success;
  cases = {
    automatic-start-hook = rejects {
      shell = shell // { shellHook = "ollama serve"; };
    };
    model-store-override = rejects {
      shell = shell // { OLLAMA_MODELS = "/not-an-actual-model-store"; };
    };
    changed-launcher-pin = rejects {
      launcher = launcher // {
        upstream = launcher.upstream // { hash = "not-the-approved-hash"; };
      };
    };
  } // lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
    cpu-only-serving-build = rejects {
      shell = shell // {
        nativeBuildInputs = map
          (package: if lib.getName package == "llama-cpp" then pkgs.llama-cpp else package)
          shell.nativeBuildInputs;
      };
    };
  };
  failures = lib.attrNames (lib.filterAttrs (_: rejected: !rejected) cases);
in
assert lib.assertMsg (failures == [ ])
  "Unsafe qualification fixtures were accepted: ${lib.concatStringsSep ", " failures}";
{
  passed = true;
  cases = builtins.attrNames cases;
}
