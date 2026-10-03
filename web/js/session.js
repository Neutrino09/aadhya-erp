// The person who is logged in (set once at start-up by app.js).
let current = null;

export const session = {
  user: () => current,
  set(user) { current = user; },
  is: (...roles) => Boolean(current && roles.includes(current.role)),
};
