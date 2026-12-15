{
  description = "zup - ClickUp time tracking Qt app";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-25.11";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = {
    self,
    nixpkgs,
    flake-utils,
  }:
    flake-utils.lib.eachDefaultSystem (
      system: let
        pkgs = nixpkgs.legacyPackages.${system};

        clickup-python-sdk = pkgs.python3Packages.buildPythonPackage rec {
          pname = "clickup-python-sdk";
          version = "2.0.1";
          format = "wheel";

          src = pkgs.fetchurl {
            url = "https://files.pythonhosted.org/packages/b4/9c/2eba76d6e1f07b35fa670652360011636057feff1df6f1ede02b63efa30c/clickup_python_sdk-2.0.1-py3-none-any.whl";
            sha256 = "sha256-paJT2oQ5sTAWe5ZlSOlmb7I1H420OG+/npqleHF36/8=";
          };

          propagatedBuildInputs = with pkgs.python3Packages; [
            requests
          ];
        };

        project = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project;
        python = pkgs.python3;
        pythonDeps = with python.pkgs; [
          appdirs
          click
          pendulum
          pyside6
          requests
          clickup-python-sdk
        ];

        zup = python.pkgs.buildPythonApplication {
          pname = project.name;
          inherit (project) version;
          pyproject = true;

          src = ./.;

          build-system = [python.pkgs.hatchling];
          dependencies = pythonDeps;

          meta = {
            inherit (project) description;
            mainProgram = "zup";
          };
        };
      in {
        packages.default = zup;

        devShells.default = pkgs.mkShell {
          packages = [
            (python.withPackages (_: pythonDeps))
            pkgs.pyright
          ];
        };
      }
    );
}
