{
  description = "zup - ClickUp time tracking Qt app";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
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

        project = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project;
        python = pkgs.python3;
        pythonDeps = with python.pkgs; [
          appdirs
          click
          pendulum
          pyside6
          requests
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
