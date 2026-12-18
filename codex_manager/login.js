// Evaluated only in the top-level authorization tab. Return a fixed status,
// never field contents or page text. The desktop remembers actions across redirects.
function advance([origin, email, done, allowConsent, password, otp]) {
    if (window !== window.top || location.origin !== origin ||
        document.readyState === "loading" || !document.body) return "waiting";

    const path = location.pathname.replace(/\/+$/, "");
    const visible = node => node.getClientRects().length > 0 &&
        node.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}) &&
        !node.closest('[hidden], [inert], [aria-hidden="true"]');
    const find = (selector, root = document) => [...root.querySelectorAll(selector)].filter(visible);
    const label = node => (node.innerText || node.getAttribute("aria-label") ||
        (node.matches('input[type="submit"]') ? node.value : ""))
        .trim().replace(/\s+/g, " ").toLowerCase();
    const matches = value => value.trim().toLowerCase() === email.toLowerCase();
    const local = form => !form || (new URL(form.action).origin === origin &&
        (!form.target || form.target === "_self"));
    const click = (action, names, root = document) => {
        if (done.includes(action)) return "waiting";
        const choices = find('button, input[type="submit"]', root)
            .filter(node => names.includes(label(node)));
        if (choices.length !== 1) return "waiting";
        const button = choices[0];
        if (button.matches(':disabled, [aria-disabled="true"], [aria-busy="true"]') ||
            !local(button.form) || button.hasAttribute("formtarget") ||
            (button.hasAttribute("formaction") && new URL(button.formAction).origin !== origin))
            return "waiting";
        button.click();
        return action;
    };
    // Used only for the authenticator-app choice on OpenAI's method-selection page.
    const choose = (action, words) => {
        if (done.includes(action)) return "waiting";
        const controls = find('button, input[type="submit"], a[href], [role="button"], [role="link"]')
            .filter(node => words.some(word => label(node).includes(word)));
        if (controls.length !== 1) return "waiting";
        const control = controls[0];
        if (control.matches(':disabled, [aria-disabled="true"], [aria-busy="true"]')) return "waiting";
        if (control.matches('a[href]')) {
            if (control.target && control.target !== "_self") return "waiting";
            try {
                if (new URL(control.href).origin !== origin) return "waiting";
            } catch (_) {
                return "waiting";
            }
        } else if (!local(control.form) || control.hasAttribute("formtarget") ||
            (control.hasAttribute("formaction") && new URL(control.formAction).origin !== origin))
            return "waiting";
        control.click();
        return action;
    };
    const inputType = node => (node.getAttribute("type") || "text").toLowerCase();
    const textLike = node => ["text", "tel", "number", "search"].includes(inputType(node));
    const writable = node => !node.disabled && !node.readOnly && !node.matches(":disabled");
    const setValue = (input, value) => {
        // Use the native setter so controlled form inputs receive a real value change.
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, value);
        input.dispatchEvent(new Event("input", {bubbles: true}));
        input.dispatchEvent(new Event("change", {bubbles: true}));
    };
    const submitNames = ["continue", "next", "verify", "submit", "confirm", "log in", "sign in",
        "继续", "下一步", "验证", "确认", "提交", "登录", "繼續", "登入"];

    const fields = find('input:not([type="hidden"]):not([type="submit"]), textarea, select');
    const bodyText = (document.body.innerText || "").replace(/\s+/g, " ").toLowerCase();
    const blocking = find('iframe[src*="challenges.cloudflare.com"], iframe[src*="captcha"]').length ||
        find('[role="alert"]').some(node => node.innerText.trim()) ||
        find('[aria-invalid="true"], [aria-modal="true"]').length;
    if (blocking) return "waiting";

    const passwordFields = find('input[type="password"], input[autocomplete*="current-password"]');
    if (passwordFields.length) {
        if (done.includes("password_submitted")) return "waiting";
        // Only fill the known sign-in password step, never sign-up or password-reset forms.
        const signInPath = /^\/(?:u\/)?log-?in(?:\/password)?$/.test(path);
        // The real page also renders a visible read-only username input for password
        // managers. Count only fields that can actually be edited.
        const editableFields = fields.filter(writable);
        if (!password || !signInPath || passwordFields.length !== 1 ||
            editableFields.length !== 1)
            return "password";
        const input = passwordFields[0];
        if (!writable(input) || !local(input.form)) return "password";
        if (input.value && input.value !== password) return "waiting";
        if (input.value !== password) setValue(input, password);
        return click("password_submitted", submitNames,
            input.form || input.closest("main") || document);
    }

    const rawCodes = find('input[name="code"], input[autocomplete="one-time-code"], ' +
        'input[inputmode="numeric"]').filter(textLike);
    const verifyPath = /\/(mfa(?:-challenge)?|totp|verify|email-verification|phone-verification|challenge)(\/|$)/.test(path);
    if (rawCodes.length || verifyPath) {
        if (path === "/mfa-challenge" && !rawCodes.length) {
            if (!otp) return "verification";
            return choose("totp_option", ["authenticator app", "authenticator",
                "验证器", "驗證器", "認證器", "認証アプリ", "認証システム", "인증 앱"]);
        }
        if (!rawCodes.length) return "verification";
        if (done.includes("code_submitted")) return "waiting";
        const authenticatorApp = /authenticator|验证器|驗證器|認證器|認証アプリ|認証システム|인증 앱/.test(bodyText);
        if (!otp || !authenticatorApp) return "verification";
        const inputs = rawCodes.filter(node => writable(node) && textLike(node) && local(node.form));
        if (!inputs.length || inputs.length !== rawCodes.length) return "verification";
        if (inputs.length > 1) {
            if (inputs.length < 4 || inputs.length > 8 || inputs.length !== otp.length ||
                !inputs.every(node => node.maxLength === 1)) return "verification";
            inputs.forEach((node, index) => setValue(node, otp[index]));
            return click("code_submitted", submitNames,
                inputs[0].form || inputs[0].closest("main") || document);
        }
        const input = inputs[0];
        if (!/^\d{6,8}$/.test(otp) || input.maxLength === 1 ||
            (input.maxLength > 0 && input.maxLength < otp.length)) return "verification";
        if (input.value !== otp) setValue(input, otp);
        return click("code_submitted", submitNames,
            input.form || input.closest("main") || document);
    }

    if (path === "/sign-in-with-chatgpt/codex/consent") {
        if (done.includes("consent")) return "waiting";
        if (!allowConsent || fields.length || find('[role="combobox"], [role="radio"]').length ||
            !find('h1, h2, [role="heading"]').some(node => /\bcodex\b/i.test(label(node))))
            return "waiting";
        const addresses = document.body.innerText.split(/[\s<>()\[\],，：:]+/).filter(s => s.includes("@"));
        if (!addresses.length) return "waiting";
        if (!addresses.every(matches)) return "different";
        return click("consent", ["continue", "allow", "authorize", "继续", "允许", "授权", "確認", "繼續"]);
    }
    if (["/choose-an-account", "/select-account"].includes(path) && !fields.length)
        return click("account", [email.toLowerCase()]);

    if (!["/log-in", "/login", "/log-in/identifier", "/u/login/identifier",
        "/log-in-or-create-account", "/oauth/authorize"].includes(path)) return "waiting";
    if (done.includes("submitted")) return "waiting";
    if (!fields.length)
        return click("email_option", ["continue with email", "使用电子邮件继续", "使用邮箱继续"]);
    if (fields.length !== 1) return "waiting";
    const input = fields[0];
    if (!input.matches('input[type="email"], input[type="text"], input:not([type])') ||
        !input.matches('[type="email"], [name="email"], [name="username"], ' +
                       '[autocomplete="email"], [autocomplete="username"], #email') ||
        input.disabled || input.readOnly || !local(input.form)) return "waiting";
    if (input.value && !matches(input.value)) return "different";
    if (!input.value) {
        if (done.includes("filled")) return "waiting";
        setValue(input, email);
        return "filled";
    }
    if (!input.validity.valid) return "waiting";
    return click("submitted", ["continue", "next", "log in", "sign in", "继续", "下一步", "登录", "繼續", "登入"],
        input.form || input.closest("main") || document);
}
