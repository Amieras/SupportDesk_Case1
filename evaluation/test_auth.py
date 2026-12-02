import auth

# Test account details
name = "Test Customer"
email = "testcustomer@example.com"
password = "TestPassword123"

print("=== TEST 1: Password Hashing ===")
hashed_password = auth.hash_password(password)

print("Original password:", password)
print("Hashed password:", hashed_password)
print("Password is hashed:", hashed_password != password)

print("\n=== TEST 2: Password Verification ===")
print("Correct password:", auth.verify_password(password, hashed_password))
print("Wrong password:", auth.verify_password("WrongPassword123", hashed_password))

print("\n=== TEST 3: Register User ===")
success, message = auth.register_user(name, email, password)
print("Success:", success)
print("Message:", message)

print("\n=== TEST 4: Login ===")
success, user = auth.login_user(email, password)
print("Success:", success)
print("User:", user)

print("\n=== TEST 5: Wrong Password Login ===")
success, user = auth.login_user(email, "WrongPassword123")
print("Success:", success)
print("User:", user)