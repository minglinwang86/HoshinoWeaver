#!/usr/bin/env bash
set -euo pipefail

work="$(mktemp -d "${RUNNER_TEMP}/hnw-rawpy-codecs.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT
prefix="$work/install"
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-12.0}"
arch="$(python -c 'import platform; print(platform.machine())')"

function fetch() {
  git init --quiet "$1"
  git -C "$1" fetch --depth 1 "$2" "$3"
  git -C "$1" checkout --detach "$3"
}

# Build static dependencies with the same deployment target as LibRaw.
fetch "$work/jpeg" https://github.com/libjpeg-turbo/libjpeg-turbo.git 4e151a4ad91001b3aa8c2ece2205c15f487ce320
cmake -S "$work/jpeg" -B "$work/jpeg-build" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_INSTALL_LIBDIR=lib \
  -DCMAKE_OSX_ARCHITECTURES="$arch" -DCMAKE_OSX_DEPLOYMENT_TARGET="$MACOSX_DEPLOYMENT_TARGET" \
  -DENABLE_SHARED=OFF -DWITH_JPEG8=ON -DWITH_SIMD=OFF -DWITH_TOOLS=OFF \
  -DWITH_TESTS=OFF -DWITH_TURBOJPEG=OFF
cmake --build "$work/jpeg-build" --target install --parallel 4

fetch "$work/lcms" https://github.com/mm2/Little-CMS.git 5176347635785e53ee5cee92328f76fda766ecc6
(
  cd "$work/lcms"
  CFLAGS="-O2 -arch $arch -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
    ./configure --prefix="$prefix" --disable-shared --without-jpeg --without-tiff --without-zlib
  make -C src -j4
  make -C src install
  make -C include install
)

sdk="$(xcrun --sdk macosx --show-sdk-path)"
cat > "$work/libraw-toolchain.cmake" <<EOF
set(CMAKE_OSX_ARCHITECTURES "$arch" CACHE STRING "")
set(JPEG_INCLUDE_DIR "$prefix/include" CACHE PATH "")
set(JPEG_LIBRARY_RELEASE "$prefix/lib/libjpeg.a" CACHE FILEPATH "")
set(LCMS2_INCLUDE_DIR "$prefix/include" CACHE PATH "")
set(LCMS2_LIBRARIES "$prefix/lib/liblcms2.a" CACHE FILEPATH "")
set(ZLIB_INCLUDE_DIR "$sdk/usr/include" CACHE PATH "")
set(ZLIB_LIBRARY_RELEASE "$sdk/usr/lib/libz.tbd" CACHE FILEPATH "")
EOF
cp "$work/jpeg/LICENSE.md" "$work/LICENSE.libjpeg-turbo"
cp "$work/jpeg/README.ijg" "$work/LICENSE.libjpeg-IJG"
cp "$work/lcms/LICENSE" "$work/LICENSE.Little-CMS"
ARCHFLAGS="-arch $arch" CMAKE_TOOLCHAIN_FILE="$work/libraw-toolchain.cmake" HNW_RAWPY_LICENSE_DIR="$work" \
  python "$GITHUB_ACTION_PATH/build.py"
