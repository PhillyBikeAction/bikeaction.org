import { defineConfig, globalIgnores } from "eslint/config";
import angular from "angular-eslint";

export default defineConfig([
  globalIgnores(["projects/**/*"]),
  {
    files: ["**/*.ts"],

    extends: [angular.configs.tsRecommended],
    processor: angular.processInlineTemplates,

    rules: {
      "@angular-eslint/prefer-standalone": "off",
      // Keep the pre-v22 change detection behavior for existing Ionic views.
      "@angular-eslint/prefer-on-push-component-change-detection": "off",

      "@angular-eslint/component-class-suffix": [
        "error",
        {
          suffixes: ["Page", "Component"],
        },
      ],

      "@angular-eslint/component-selector": [
        "error",
        {
          type: "element",
          prefix: "app",
          style: "kebab-case",
        },
      ],

      "@angular-eslint/directive-selector": [
        "error",
        {
          type: "attribute",
          prefix: "app",
          style: "camelCase",
        },
      ],
    },
  },
  {
    files: ["**/*.html"],
    extends: [angular.configs.templateRecommended],
    rules: {},
  },
]);
