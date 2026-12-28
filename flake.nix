{
  description = "NixOS, Linux, and Darwin configuration";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

    antigravity-nix = {
      url = "github:jacopone/antigravity-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    home-manager = {
      url = "github:nix-community/home-manager";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nix-darwin = {
      url = "github:LnL7/nix-darwin";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nix-homebrew = {
      url = "github:zhaofengli/nix-homebrew";
    };

    mac-app-util = {
      url = "github:hraban/mac-app-util";
    };

    elegant-grub2-themes = {
      url = "github:vinceliuice/Elegant-grub2-themes";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, home-manager, nix-darwin, nix-homebrew, mac-app-util, ... }@inputs:
    let
      linuxSystem = "x86_64-linux";
      darwinSystem = "aarch64-darwin"; # Assuming Apple Silicon; change to x86_64-darwin if Intel
      synergyVersion = "3.9.1";

      antigravityOverlay = final: prev: {
        antigravity = inputs.antigravity-nix.packages.${final.stdenv.hostPlatform.system}.default;
      };
      antigravityModule = { nixpkgs.overlays = [ antigravityOverlay ]; };

      pkgsFor = system: import nixpkgs {
        inherit system;
        overlays = [ antigravityOverlay ];
        config = {
          allowUnfree = true;
          permittedInsecurePackages = [
            "openssl-1.1.1w"
          ];
        };
      };
      linuxPkgs = pkgsFor linuxSystem;
      darwinPkgs = pkgsFor darwinSystem;
      qualificationFor = pkgs: import ./modules/templates/dev/local-llm-qualification.nix {
        inherit pkgs;
        launcher = pkgs.callPackage ./packages/llamactl { };
        nixpkgsRevision = nixpkgs.rev;
      };
      qualificationEnvironments = {
        "${linuxSystem}" = qualificationFor linuxPkgs;
        "${darwinSystem}" = qualificationFor darwinPkgs;
      };
      elegantGrubThemeSource = inputs.elegant-grub2-themes.packages.${linuxSystem}.default;
      installSynergy = pkgs: pkgs.writeShellScriptBin "install-synergy" ''
        export PATH="${pkgs.lib.makeBinPath ([ pkgs.curl pkgs.coreutils ] ++ pkgs.lib.optional pkgs.stdenv.isLinux pkgs.ostree)}:$PATH"
        exec ${pkgs.bash}/bin/bash ${./install-synergy.sh} ${nixpkgs.lib.escapeShellArg synergyVersion} "$@"
      '';
    in
    {
      # Group 1: NixOS Development Machines
      nixosConfigurations = {
        vm-nixos = nixpkgs.lib.nixosSystem {
          system = linuxSystem;
          specialArgs = { isHomeManager = false; inherit synergyVersion; };
          modules = [ ./hosts/nixos/vm-nixos/configuration.nix ];
        };
        tw-nixos = nixpkgs.lib.nixosSystem {
          system = linuxSystem;
          specialArgs = { isHomeManager = false; inherit elegantGrubThemeSource synergyVersion; };
          modules = [ antigravityModule ./hosts/nixos/tw-nixos/configuration.nix ];
        };
        lp-nixos-mariac = nixpkgs.lib.nixosSystem {
          system = linuxSystem;
          specialArgs = { isHomeManager = false; inherit synergyVersion; };
          modules = [ ./hosts/nixos/lp-nixos-mariac/configuration.nix ];
        };
      };

      # Group 2: Non-NixOS Linux Machines (Standalone Home Manager)
      homeConfigurations = {
        "dragosc@tw-fedora" = home-manager.lib.homeManagerConfiguration {
          pkgs = linuxPkgs;
          extraSpecialArgs = { isHomeManager = true; inherit synergyVersion; };
          modules = [ ./hosts/linux/tw-fedora/home.nix ];
        };
        "dragosc@tw-ubuntu" = home-manager.lib.homeManagerConfiguration {
          pkgs = linuxPkgs;
          extraSpecialArgs = { isHomeManager = true; inherit synergyVersion; };
          modules = [ ./hosts/linux/tw-ubuntu/home.nix ];
        };
        "dragosc@tw-omarchy" = home-manager.lib.homeManagerConfiguration {
          pkgs = linuxPkgs;
          extraSpecialArgs = { isHomeManager = true; inherit synergyVersion; };
          modules = [ ./hosts/linux/tw-omarchy/home.nix ];
        };
        "dragosc@wsl-ubuntu" = home-manager.lib.homeManagerConfiguration {
          pkgs = linuxPkgs;
          extraSpecialArgs = { isHomeManager = true; inherit synergyVersion; };
          modules = [ ./hosts/linux/wsl-ubuntu/home.nix ];
        };
        "dragosc@wsl-fedora" = home-manager.lib.homeManagerConfiguration {
          pkgs = linuxPkgs;
          extraSpecialArgs = { isHomeManager = true; inherit synergyVersion; };
          modules = [ ./hosts/linux/wsl-fedora/home.nix ];
        };
        "dragosc@vm-ubuntu" = home-manager.lib.homeManagerConfiguration {
          pkgs = linuxPkgs;
          extraSpecialArgs = { isHomeManager = true; inherit synergyVersion; };
          modules = [ ./hosts/linux/vm-ubuntu/home.nix ];
        };
        "dragosc@vm-fedora" = home-manager.lib.homeManagerConfiguration {
          pkgs = linuxPkgs;
          extraSpecialArgs = { isHomeManager = true; inherit synergyVersion; };
          modules = [ ./hosts/linux/vm-fedora/home.nix ];
        };
      };

      # Group 3: macOS
      darwinConfigurations = {
        mac-m1 = nix-darwin.lib.darwinSystem {
          system = darwinSystem;
          specialArgs = { isHomeManager = false; inherit home-manager mac-app-util synergyVersion; };
          modules = [
            nix-homebrew.darwinModules.nix-homebrew
            mac-app-util.darwinModules.default
            antigravityModule
            ./hosts/darwin/mac-m1/configuration.nix
          ];
        };
        mac-m5 = nix-darwin.lib.darwinSystem {
          system = darwinSystem;
          specialArgs = { isHomeManager = false; inherit home-manager mac-app-util synergyVersion; };
          modules = [
            nix-homebrew.darwinModules.nix-homebrew
            mac-app-util.darwinModules.default
            antigravityModule
            ./hosts/darwin/mac-m5/configuration.nix
          ];
        };
      };

      devShells = nixpkgs.lib.mapAttrs
        (_: qualification: {
          local-llm-qualification = qualification.shell;
        })
        qualificationEnvironments;

      checks = nixpkgs.lib.mapAttrs
        (system: qualification: {
          local-llm-qualification = qualification.check;
          antigravity-current = import ./tests/antigravity.nix {
            pkgs = pkgsFor system;
            expected = inputs.antigravity-nix.packages.${system}.default;
            packageLists =
              if system == linuxSystem then [
                self.nixosConfigurations.tw-nixos.config.environment.systemPackages
                self.homeConfigurations."dragosc@tw-fedora".config.home.packages
                self.homeConfigurations."dragosc@tw-ubuntu".config.home.packages
                self.homeConfigurations."dragosc@tw-omarchy".config.home.packages
              ] else [
                self.darwinConfigurations.mac-m1.config.home-manager.users.dragosc.home.packages
                self.darwinConfigurations.mac-m5.config.home-manager.users.dragosc.home.packages
              ];
          };
        })
        qualificationEnvironments;

      packages = {
        "${linuxSystem}" = {
          install-synergy = installSynergy linuxPkgs;
          llamactl-qualification = qualificationEnvironments.${linuxSystem}.launcher;
          local-llm = linuxPkgs.callPackage ./packages/local-llm { };
        };
        "${darwinSystem}" = {
          install-synergy = installSynergy darwinPkgs;
          llamactl-qualification = qualificationEnvironments.${darwinSystem}.launcher;
          local-llm = darwinPkgs.callPackage ./packages/local-llm { };
        };
      };

      apps = {
        "${linuxSystem}".local-llm = {
          type = "app";
          program = "${self.packages.${linuxSystem}.local-llm}/bin/local-llm";
        };
        "${darwinSystem}".local-llm = {
          type = "app";
          program = "${self.packages.${darwinSystem}.local-llm}/bin/local-llm";
        };
      };

      lib.synergyVersion = synergyVersion;
      lib.localLlmQualification = nixpkgs.lib.mapAttrs
        (_: qualification: {
          inherit (qualification) inventory tests;
        })
        qualificationEnvironments;
    };
}
