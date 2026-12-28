{ gdscript-formatter }:

gdscript-formatter.overrideAttrs (old: {
  # 0.28.0 assumes a test executable layout that Cargo does not guarantee.
  # Use Cargo's binary path while retaining the complete upstream test suite.
  patches = (old.patches or [ ]) ++ [ ./cli-test-binary.patch ];
})
