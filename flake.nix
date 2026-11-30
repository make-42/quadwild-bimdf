{
  description = "QuadWild-BIMDF development environment";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
 };

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs {
        inherit system;
      };
    in
    {
      devShells.${system}.default = pkgs.mkShell {
        packages = with pkgs; [
          gcc13
          gnumake
          cmake
          ninja
          binutils
          pkg-config
          git
          git-lfs
          gdb
        ];

        shellHook = ''
          export CC=${pkgs.gcc13}/bin/gcc
          export CXX=${pkgs.gcc13}/bin/g++

          echo "QuadWild-BIMDF build environment"
          echo "Compiler: $(gcc --version | head -n1)"
          echo "CMake: $(cmake --version | head -n1)"
        '';
      };
    };
}
