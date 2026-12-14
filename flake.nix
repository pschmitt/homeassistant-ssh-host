{
  description = "Home Assistant custom component: SSH Host";

  inputs.nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      forAllSystems = nixpkgs.lib.genAttrs [
        "x86_64-linux"
        "aarch64-linux"
      ];
    in
    {
      # pkgs.home-assistant-custom-components.ssh_host
      overlays.default = final: prev: {
        home-assistant-custom-components = prev.home-assistant-custom-components // {
          ssh_host = final.callPackage ./nix/package.nix { };
        };
      };

      packages = forAllSystems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        {
          ssh_host = pkgs.callPackage ./nix/package.nix { };
          default = self.packages.${system}.ssh_host;
        }
      );

      formatter = forAllSystems (system: nixpkgs.legacyPackages.${system}.nixfmt);
    };
}
