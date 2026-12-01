{
  description = "QuadWild-BIMDF development environment";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = {
    self,
    nixpkgs,
  }: let
    system = "x86_64-linux";
    pkgs = import nixpkgs {inherit system;};

    mingw = pkgs.pkgsCross.mingw-msvcrt-x86_64;

    commonTools = with pkgs; [
      gnumake
      cmake
      ninja
      pkg-config
      git
      git-lfs
      gmm
    ];
  in {
    devShells.${system} = {
      # Native Linux build
      default = pkgs.mkShell {
        packages =
          commonTools
          ++ (with pkgs; [
            gcc13
            binutils
            gdb
          ]);

        shellHook = ''
          export CC=${pkgs.gcc13}/bin/gcc
          export CXX=${pkgs.gcc13}/bin/g++

          echo "QuadWild-BIMDF build environment (Linux)"
          echo "Compiler: $(gcc --version | head -n1)"
          echo "CMake: $(cmake --version | head -n1)"
        '';
      };

      # Windows cross build via mingw-w64
      windows = pkgs.mkShell {
        packages =
          commonTools
          ++ [
            mingw.stdenv.cc
          ];

        shellHook = ''
          export CC=x86_64-w64-mingw32-gcc
          export CXX=x86_64-w64-mingw32-g++

          cat > mingw-toolchain.cmake <<EOF
          set(CMAKE_SYSTEM_NAME Windows)
          set(CMAKE_C_COMPILER   x86_64-w64-mingw32-gcc)
          set(CMAKE_CXX_COMPILER x86_64-w64-mingw32-g++)
          set(CMAKE_RC_COMPILER  x86_64-w64-mingw32-windres)
          set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
          set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
          set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
          EOF

          echo "QuadWild-BIMDF build environment (Windows cross, mingw-w64)"
          echo "Compiler: $($CC --version | head -n1)"
        '';
        # Compile with:
        # cmake -B build-win -GNinja   -DCMAKE_TOOLCHAIN_FILE=mingw-toolchain.cmake   -DCMAKE_BUILD_TYPE=Release   -DSATSUMA_ENABLE_BLOSSOM5=0   -DCMAKE_EXE_LINKER_FLAGS="-static"   -DCMAKE_INTERPROCEDURAL_OPTIMIZATION=OFF   -DCMAKE_C_FLAGS="-DWIN32 -D__STDC_WANT_SECURE_LIB__=0"   -DCMAKE_CXX_FLAGS="-DWIN32 -D__STDC_WANT_SECURE_LIB__=0 -Wno-template-body"
        # cmake --build build-win -- -k 0
      };
    };
  };
}
