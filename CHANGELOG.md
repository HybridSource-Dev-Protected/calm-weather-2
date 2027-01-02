# Changelog

## [1.2.0](https://github.com/HybridSource-Dev-Protected/calm-weather-2/compare/v1.1.4...v1.2.0) (2027-01-02)


### New

* add spotter reports ([#9](https://github.com/HybridSource-Dev-Protected/calm-weather-2/issues/9)) ([ee7390d](https://github.com/HybridSource-Dev-Protected/calm-weather-2/commit/ee7390daa6fdd260803373eddd210db457ece067))
* add the CALM web app ([a22b181](https://github.com/HybridSource-Dev-Protected/calm-weather-2/commit/a22b181f18dc24b3f548cc7df89442c58221bbe9))
* add the CALM web app ([2d72a35](https://github.com/HybridSource-Dev-Protected/calm-weather-2/commit/2d72a35802f8d8a2e78941f007a25e93fa701192))


### Documentation

* add a contributing guide ([#7](https://github.com/HybridSource-Dev-Protected/calm-weather-2/issues/7)) ([ab61caf](https://github.com/HybridSource-Dev-Protected/calm-weather-2/commit/ab61caf8710fabd90a01b5978f4d42afa1f08eed))

## [1.1.4](https://github.com/darkmatter91/calmweatherio/compare/v1.1.3...v1.1.4) (2026-12-23)


### Fixes

* **radar:** ignore rotation readings that sit in radar noise ([4badd66](https://github.com/darkmatter91/calmweatherio/commit/4badd66ca70bbe1bbc5d10c995a571e7f30214c1))
* **radar:** stop leaving map files open after each image ([2c32284](https://github.com/darkmatter91/calmweatherio/commit/2c32284c0a4d7c48c1ee4a19d668f7c4d981cb4d))
* **scan:** use less memory while processing radar ([e050e2e](https://github.com/darkmatter91/calmweatherio/commit/e050e2e3ecc41dacd3f547a6ff1d81fbf699f821))
* stop leaving map files open and use less memory in scans ([ff1800b](https://github.com/darkmatter91/calmweatherio/commit/ff1800b8a1e863f4790da963c1f7293b21104036))

## [1.1.3](https://github.com/darkmatter91/calmweatherio/compare/v1.1.2...v1.1.3) (2026-12-22)


### Fixes

* **ui:** make alert cards solid over the map ([cbc7dfb](https://github.com/darkmatter91/calmweatherio/commit/cbc7dfb19282f2d414ea41fbfeda65c1e6b6f0fb))
* **ui:** make alert cards solid over the map ([d698021](https://github.com/darkmatter91/calmweatherio/commit/d69802112116bb5a2c8220e3c290526466ec0aa3))
* **ui:** show wind shear on storm cards ([4e4a9ba](https://github.com/darkmatter91/calmweatherio/commit/4e4a9ba185e3fee5ee053402e2fc83d5c7e37488))
* **ui:** show wind shear on storm cards ([10cf3dc](https://github.com/darkmatter91/calmweatherio/commit/10cf3dc6e3010aa666029069aad034f62ee8e101))

## [1.1.2](https://github.com/darkmatter91/calmweatherio/compare/v1.1.1...v1.1.2) (2026-12-22)


### Fixes

* **scan:** score new warnings sooner ([eb956cb](https://github.com/darkmatter91/calmweatherio/commit/eb956cb2f8f470768383f4fae7f0037759524ea2))
* **scan:** score new warnings sooner ([7dc2173](https://github.com/darkmatter91/calmweatherio/commit/7dc2173cd76bd5de0b9c5ba0dde8b37e6be1c8ad))

## [1.1.1](https://github.com/darkmatter91/calmweatherio/compare/v1.1.0...v1.1.1) (2026-12-22)


### Faster

* **scan:** reuse parsed radar files across scan points ([882e279](https://github.com/darkmatter91/calmweatherio/commit/882e279f56307458eeb8b4ecd5b1e6d79f41ee3a))
* **scan:** reuse parsed radar files across scan points ([bd00719](https://github.com/darkmatter91/calmweatherio/commit/bd007193abe4288e07c44359df09f298bbf85f79))

## [1.1.0](https://github.com/darkmatter91/calmweatherio/compare/7290bfe...v1.1.0) (2026-12-22)


### New

* **scoring:** score storms from STP and the radar AI on both scan paths ([77f7f79](https://github.com/darkmatter91/calmweatherio/commit/77f7f79d326f7d59e6e4ac7a4eca09669aa88fe8))
* **stats:** record when a storm's tier rises ([b4594d8](https://github.com/darkmatter91/calmweatherio/commit/b4594d82172350ad2d36426119780e7e7482e1db))


### Fixes

* **tiers:** make the page and the saved record carry the same tier ([66d59a8](https://github.com/darkmatter91/calmweatherio/commit/66d59a8072e30280a42f56b4a1f3e0e1af59adb2))


### Pipeline

* test every PR, bundle releases and add a safe deploy script ([d57639b](https://github.com/darkmatter91/calmweatherio/commit/d57639bdcbbed6c930007bdfe81dc3d0b790d96d))
