import type { Config } from "tailwindcss";

const v = (n: string) => `var(--${n})`;

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: v("bg"), surface: v("surface"), surface2: v("surface-2"), ink: v("ink"), ink2: v("ink-2"), ink3: v("ink-3"),
        line: v("line"), glass: v("glass"), glass2: v("glass-2"), glass3: v("glass-3"), steel: v("steel"), cyan: v("cyan"),
        gain: v("gain"), loss: v("loss"), warn: v("warn"), accent: v("accent"),
      },
      fontFamily: { body: v("f-body"), logo: v("f-logo") },
      borderRadius: { card: "12px" },
    },
  },
  plugins: [],
};

export default config;
