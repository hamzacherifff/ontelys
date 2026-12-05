import next from "eslint-config-next";

const config = [...next, { ignores: ["out/**", ".next/**", "e2e/**", "playwright-report/**"] }];

export default config;
