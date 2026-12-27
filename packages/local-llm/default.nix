{ lib, stdenvNoCC, python313, makeWrapper }:

let
  runtimeFiles = [
    "backend_process.py"
    "catalog.py"
    "cli.py"
    "librechat.py"
    "llama_backend.py"
    "lm_studio_backend.py"
    "mlx_backend.py"
    "mlx_worker.py"
    "models.yaml"
    "ollama_backend.py"
    "server.py"
    "yaml_io.py"
  ];
in
stdenvNoCC.mkDerivation {
  pname = "local-llm";
  version = "0.1.0";

  src = ../../local-llm;
  dontConfigure = true;
  dontBuild = true;

  nativeBuildInputs = [ makeWrapper ];

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/share/local-llm" "$out/bin"
    ${lib.concatMapStringsSep "\n" (file: ''
      install -Dm644 "${file}" "$out/share/local-llm/${file}"
    '') runtimeFiles}
    chmod 755 "$out/share/local-llm/cli.py" "$out/share/local-llm/server.py"
    makeWrapper "${python313}/bin/python3" "$out/bin/local-llm" \
      --add-flags "-B" \
      --add-flags "$out/share/local-llm/cli.py"
    runHook postInstall
  '';

  meta = {
    description = "Unified OpenAI-compatible Local LLM server CLI with YAML catalog and LibreChat integration";
    license = lib.licenses.mit;
    platforms = [ "x86_64-linux" "aarch64-darwin" ];
    mainProgram = "local-llm";
  };
}
