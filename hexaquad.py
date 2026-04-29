

def int_to_hex4(num):
    if num == 0:
        return "0"
    hex_chars = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ$%"
    result = ""
    is_negative = num < 0
    num = abs(num)
    while num > 0:
        remainder = num % 64
        result = hex_chars[remainder] + result
        num //= 64
    if is_negative:
        result = "-" + result
    return result

def hex4_to_int(hex_string):
    hex_string = hex_string.upper()  # Ensure uniform case
    hex_digits = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ$%"
    result = 0
    for char in hex_string:
        value = hex_digits.index(char)  # Find the value of the hex digit
        result = result * 64 + value   # Multiply current result by 16 and add the value
    return result