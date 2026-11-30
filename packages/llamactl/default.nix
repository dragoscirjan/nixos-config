# Qualification candidate only: package upstream binaries, not a reproduced source build.
{ lib, stdenvNoCC, stdenv, fetchurl, autoPatchelfHook }:

let
  version = "0.23.1";
  releases = {
    x86_64-linux = {
      platform = "linux-amd64";
      hash = "sha256-Oia/fye22kunu76bguMsDGnFJBN/RBy0IPzobJFtlk0=";
      sha256 = "3a26bf7f27b6da4ba7bbbe9b82e32c0c69c524137f441cb420fce86c916d964d";
    };
    aarch64-darwin = {
      platform = "macos-arm64";
      hash = "sha256-DFX9BLousHe1CbJ8Vt2kF7+rDmdm6LaBHBijqWPri7s=";
      sha256 = "0c55fd04ba2eb077b509b27c56dda417bfab0e6766e8b6811c18a3a963eb8bbb";
    };
  };
  release = releases.${stdenvNoCC.hostPlatform.system} or
    (throw "The llamactl qualification package supports x86_64-linux and aarch64-darwin only");
  artifact = "llamactl-v${version}-${release.platform}.tar.gz";
  url = "https://github.com/lordmathis/llamactl/releases/download/v${version}/${artifact}";
in
stdenvNoCC.mkDerivation {
  pname = "llamactl-qualification";
  inherit version;

  src = fetchurl {
    inherit url;
    inherit (release) hash;
  };
  sourceRoot = ".";
  dontConfigure = true;
  dontBuild = true;
  dontStrip = true;

  nativeBuildInputs = lib.optionals stdenvNoCC.hostPlatform.isLinux [ autoPatchelfHook ];
  buildInputs = lib.optionals stdenvNoCC.hostPlatform.isLinux [ stdenv.cc.cc.lib ];

  installPhase = ''
    runHook preInstall
    install -Dm755 llamactl "$out/bin/llamactl"
    install -Dm644 ${./LICENSE} "$out/share/licenses/llamactl/LICENSE"
    runHook postInstall
  '';

  passthru.upstream = {
    inherit artifact url version;
    inherit (release) hash sha256;
    revision = "aaacae15c42bd6a07534ac9950983e8e128e47c0";
    provenance = "upstream-release-binary";
  };

  meta = {
    description = "Pinned llamactl binary candidate for opt-in local LLM qualification";
    homepage = "https://github.com/lordmathis/llamactl";
    license = lib.licenses.mit;
    platforms = builtins.attrNames releases;
    mainProgram = "llamactl";
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
