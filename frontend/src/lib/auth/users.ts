import bcryptjs from "bcryptjs";

export interface User {
  id: string;
  name: string;
  email: string;
  passwordHash: string;
}

// Pre-computed bcrypt hashes (cost 10) to avoid blocking hashSync on every import.
// To regenerate: node -e "const b=require('bcryptjs'); console.log(b.hashSync('password',10))"
export const USERS: User[] = [
  {
    id: "abhirup",
    name: "Abhirup Ghosh",
    email: "abhirup.ghosh@abhirupghosh.com",
    passwordHash: "$2b$10$.9vHRGEfssRIyEAqBPmS7esGmgLG2MX3viGbJKc6KKGnCBwhXRi.a", // neura-admin-2024
  },
  {
    id: "sam",
    name: "Sam Rivera",
    email: "sam.basu@abhirupghosh.com",
    passwordHash: "$2b$10$jMHCDpIHUBDM8K8a//9N9.YsPIAXUxyRN1tpX5yOKMV683rDOHISm", // neura-sam-2024
  },
  {
    id: "girish",
    name: "Girish Koppar",
    email: "girish.koppar@abhirupghosh.com",
    passwordHash: "$2b$10$TWU7Sckv/BkRHmNnHo1us.YlIfsa9vi9hRbOAbsJ37oTmOohy0AEO", // neura-girish-2024
  },
];

export function findUser(email: string): User | undefined {
  return USERS.find((u) => u.email === email);
}

export function verifyPassword(plain: string, hash: string): boolean {
  return bcryptjs.compareSync(plain, hash);
}
