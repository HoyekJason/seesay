// NativeWind (Tailwind for React Native): className is turned into styles at build time.
// Nothing native is added — it runs in Expo Go (it uses Reanimated, which Expo Go includes).
module.exports = function (api) {
  api.cache(true)
  return {
    presets: [['babel-preset-expo', { jsxImportSource: 'nativewind' }], 'nativewind/babel'],
  }
}
