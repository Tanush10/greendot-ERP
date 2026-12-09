// Sets the address of the school's live site that the app opens.
// Usage: npm run set-address -- https://erp.greendotinternationalschool.com
// It changes capacitor.config.json and www/offline.html, then copies the change into the Android and
// iOS projects.
const fs = require("fs");
const path = require("path");
const { execSync } = require("child_process");

const address = (process.argv[2] || "").replace(/\/+$/, "");
if (!/^https:\/\/[a-z0-9.-]+$/i.test(address)) {
	console.error("Give the site's address starting with https://, for example:");
	console.error("  npm run set-address -- https://erp.greendotinternationalschool.com");
	process.exit(1);
}

const root = path.join(__dirname, "..");
const configFile = path.join(root, "capacitor.config.json");
const config = JSON.parse(fs.readFileSync(configFile, "utf8"));
config.server.url = address;
fs.writeFileSync(configFile, JSON.stringify(config, null, "\t") + "\n");

const offlineFile = path.join(root, "www", "offline.html");
const offline = fs.readFileSync(offlineFile, "utf8")
	.replace(/const SCHOOL_ADDRESS = "[^"]*";/, `const SCHOOL_ADDRESS = "${address}";`);
fs.writeFileSync(offlineFile, offline);

execSync("npx cap sync", { cwd: root, stdio: "inherit" });
console.log(`The app now opens ${address}`);
