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
    gmmPatched = pkgs.gmm.overrideAttrs (old: {
      postPatch =
        (old.postPatch or "")
        + ''
          substituteInPlace include/gmm/gmm_solver_Schwarz_additive.h \
            --replace-fail "gmm::MUMPS_solve(M.vMloc[i], x, w);" \
                           'GMM_ASSERT1(false, "MUMPS not available");'
        '';
    });

    commonTools = with pkgs; [
      gnumake
      cmake
      ninja
      pkg-config
      git
      git-lfs
      gmmPatched
    ];
  in {
    devShells.${system} = {
      # Native Linux build
      default = pkgs.mkShell {
        packages =
          commonTools
          ++ (with pkgs; [
            gcc
            binutils
            gdb
          ]);

        shellHook = ''
          export CC=${pkgs.gcc13}/bin/gcc
          export CXX=${pkgs.gcc13}/bin/g++
          root=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
          # Apply a patch to a submodule if not already applied (idempotent).
          apply_patch() {
            dir="$root/$1"; patch="$root/patches/$2"
            [ -f "$patch" ] || return 0
            if git -C "$dir" apply --reverse --check "$patch" 2>/dev/null; then
              :  # already applied
            elif git -C "$dir" apply --check "$patch" 2>/dev/null; then
              git -C "$dir" apply "$patch" && echo "patched $1"
            else
              echo "WARNING: patches/$2 does not apply cleanly to $1"
            fi
          }
          apply_patch libs/vcglib vcglib-grid-closest.patch

          cmake-linux() {
            cmake -B "$root/build" -GNinja \
              -DCMAKE_BUILD_TYPE=Release \
              -DSATSUMA_ENABLE_BLOSSOM5=1 \
              -DCMAKE_SKIP_INSTALL_RULES=ON \
              -DCMAKE_INTERPROCEDURAL_OPTIMIZATION=ON "$@" \
              && cmake --build "$root/build" && cp -r config build/Build/bin/
          }

          echo "QuadWild-BIMDF (Linux, Blossom V, no Gurobi)"
          echo "Run: cmake-linux"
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
          root=$(git rev-parse --show-toplevel 2>/dev/null || pwd)

          # Apply a patch to a submodule if not already applied
          apply_patch() {
            dir="$root/$1"; patch="$root/patches/$2"
            [ -f "$patch" ] || return 0
            if git -C "$dir" apply --reverse --check "$patch" 2>/dev/null; then
              :  # already applied
            elif git -C "$dir" apply --check "$patch" 2>/dev/null; then
              git -C "$dir" apply "$patch" && echo "patched $1"
            else
              echo "WARNING: patches/$2 does not apply cleanly to $1"
            fi
          }
          apply_patch libs/CoMISo     comiso-mingw.patch
          apply_patch libs/json       json-mingw.patch
          apply_patch libs/timekeeper timekeeper-mingw.patch

          # Undo all patches (to get clean submodules back)
          unpatch-win() {
            for p in libs/CoMISo:comiso-mingw.patch libs/json:json-mingw.patch libs/timekeeper:timekeeper-mingw.patch; do
              git -C "$root/''${p%%:*}" apply --reverse "$root/patches/''${p##*:}" 2>/dev/null
            done
          }

          cat > "$root/mingw-toolchain.cmake" <<EOF
          set(CMAKE_SYSTEM_NAME Windows)
          set(CMAKE_C_COMPILER   x86_64-w64-mingw32-gcc)
          set(CMAKE_CXX_COMPILER x86_64-w64-mingw32-g++)
          set(CMAKE_RC_COMPILER  x86_64-w64-mingw32-windres)
          set(CMAKE_C_FLAGS_INIT   "-DWIN32")
          set(CMAKE_CXX_FLAGS_INIT "-DWIN32 -Wno-template-body")
          set(CMAKE_EXE_LINKER_FLAGS_INIT "-static")
          set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
          set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
          set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
          EOF

          cmake-win() {
            cmake -B "$root/build-win" -GNinja \
              -DCMAKE_TOOLCHAIN_FILE="$root/mingw-toolchain.cmake" \
              -DCMAKE_BUILD_TYPE=Release \
              -DSATSUMA_ENABLE_BLOSSOM5=0 \
              -DCMAKE_SKIP_INSTALL_RULES=ON \
              -DCMAKE_INTERPROCEDURAL_OPTIMIZATION=OFF "$@" \
              && cmake --build "$root/build-win" && cp -r config build-win/Build/bin/
          }

          echo "QuadWild-BIMDF (Windows cross, mingw-w64, no Blossom V, no Gurobi)"
          echo "Run: cmake-win    (undo submodule patches: unpatch-win)"
        '';
      };
    };
  };
}
