#!/bin/bash
# Build the offline multilingual speech checker with the Apple silicon baseline.
set -euo pipefail
cd "$(dirname "$0")/.."
out="${BUILD_DIR:-$PWD/dist}"
src="$out/whisper"
build="$out/whisper-build"
model="$out/ggml-base.bin"
mkdir -p "$out/Media/lib"
if [[ ! -d "$src/.git" ]]; then
  git clone --depth=1 --branch v1.8.7 https://github.com/ggml-org/whisper.cpp.git "$src"
fi
[[ "$(git -C "$src" rev-parse HEAD)" == 48f628a84833905ee4a0658ee6d4a5c915ce1997 ]]
git -C "$src" diff --exit-code HEAD --quiet
if [[ ! -f "$model" ]]; then
  curl --fail --location --retry 3 --remove-on-error -o "$model" \
    https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin
fi
echo "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe  $model" | shasum -a 256 -c -
cmake -S "$src" -B "$build" -DBUILD_SHARED_LIBS=OFF -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_DEPLOYMENT_TARGET=15.0 -DWHISPER_BUILD_EXAMPLES=OFF -DWHISPER_BUILD_TESTS=OFF \
  -DGGML_METAL=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_BLAS=OFF \
  -DGGML_CPU_ARM_ARCH=armv8.2-a+dotprod -DGGML_ACCELERATE=ON
cmake --build "$build" --target whisper --parallel 6
xcrun clang++ -std=c++17 -O3 -dynamiclib -mmacosx-version-min=15.0 \
  -I"$src/include" -I"$src/ggml/include" script/speech.cpp \
  "$build/src/libwhisper.a" "$build/ggml/src/"libggml{,-cpu,-base}.a \
  -framework Accelerate -install_name @rpath/libSpeech.dylib -o "$out/Media/lib/libSpeech.dylib"
cp "$model" "$out/Media/"
cp "$src/LICENSE" "$out/Media/whisper.cpp-LICENSE.txt"
