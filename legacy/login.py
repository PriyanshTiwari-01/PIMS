import customtkinter as ctk
import sqlite3
from tkinter import messagebox
import main  # ✅ Import main application
from PIL import Image  # ✅ For image/logo support
import sys  # ✅ For exiting the application properly

class Login(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.iconbitmap("login.ico")  # ✅ Set the window icon
        self.title("Login | Inventory Management")
        self.geometry("600x400")  # ✅ Smaller, centered window
        self.resizable(False, False)

        # ✅ Center the login window
        self.eval('tk::PlaceWindow . center')

        # ✅ Bind Enter key to login button
        self.bind("<Return>", lambda event: self.check_credentials())  

        # ✅ Handle window close event
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        # ✅ Database Connection
        self.conn = sqlite3.connect("inventory.db")
        self.cursor = self.conn.cursor()

        # ✅ Ensure users table exists
        self.create_users_table()

        # 🌟 MAIN FRAME
        main_frame = ctk.CTkFrame(self, fg_color="white", corner_radius=10)
        main_frame.pack(fill="both", expand=True, padx=20, pady=20)

        # ✅ Logo (Optional)
        try:
            logo = ctk.CTkImage(light_image=Image.open("icon2.png"), size=(80, 80))
            logo_label = ctk.CTkLabel(main_frame, text="", image=logo)
            logo_label.pack(pady=(10, 5))
        except:
            logo_label = ctk.CTkLabel(main_frame, text="IMS", font=("Arial", 30, "bold"), text_color="black")
            logo_label.pack(pady=(10, 5))

        ctk.CTkLabel(main_frame, text="Welcome to Inventory Management", font=("Arial", 16, "bold")).pack()
        ctk.CTkLabel(main_frame, text="Login to continue", font=("Arial", 12), text_color="gray").pack(pady=5)

        # ✅ Username & Password Fields
        self.username_entry = ctk.CTkEntry(main_frame, placeholder_text="Username", font=("Arial", 14))
        self.username_entry.pack(pady=10, fill="x", padx=50)

        self.password_entry = ctk.CTkEntry(main_frame, placeholder_text="Password", show="*", font=("Arial", 14))
        self.password_entry.pack(pady=10, fill="x", padx=50)

        # ✅ Login Button
        login_button = ctk.CTkButton(main_frame, text="Login", font=("Arial", 14), fg_color="#003366", command=self.check_credentials)
        login_button.pack(pady=15)

    def create_users_table(self):
        """✅ Create users table and insert default admin account if not exists."""
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS USERS (
                ID INTEGER PRIMARY KEY AUTOINCREMENT,
                USERNAME TEXT UNIQUE NOT NULL,
                PASSWORD TEXT NOT NULL
            )
        ''')

        # ✅ Insert default admin account if table is empty
        self.cursor.execute("SELECT COUNT(*) FROM USERS")
        if self.cursor.fetchone()[0] == 0:
            self.cursor.execute("INSERT INTO USERS (USERNAME, PASSWORD) VALUES (?, ?)", ("admin", "admin123"))
            self.conn.commit()

    def check_credentials(self):
        """✅ Validate login credentials."""
        username = self.username_entry.get().strip()
        password = self.password_entry.get().strip()

        self.cursor.execute("SELECT * FROM USERS WHERE USERNAME = ? AND PASSWORD = ?", (username, password))
        user = self.cursor.fetchone()

        if user:
            self.conn.close()  # ✅ Close database connection before opening main app
            self.destroy()  # ✅ Close login window
            main.start_main_app()  # ✅ Open main application
        else:
            messagebox.showerror("Login Failed", "Invalid username or password!")

    def on_close(self):
        """✅ Handle window close event - close DB & exit."""
        self.conn.close()  # ✅ Ensure database connection is closed
        print("❌ Login window closed! Database connection closed.")
        sys.exit()  # ✅ Exit the application properly

# ✅ Start the login window properly
if __name__ == "__main__":
    app = Login()
    app.mainloop()
