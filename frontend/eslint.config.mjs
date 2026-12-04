import next from "eslint-config-next";

export default [...next, { ignores: ["out/**", ".next/**", "e2e/**", "playwright-report/**"] }];
