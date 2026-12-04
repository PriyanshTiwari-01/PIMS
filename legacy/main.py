import customtkinter as ctk
from dashboard import Dashboard
from inventory import InventoryManagement  
from stock_alert import StockAlert
from about import AboutUs  
from database import Database  
import login  

ctk.set_appearance_mode('Light')
ctk.set_default_color_theme('blue')

# ✅ Create the main window (Initially hidden)
root = ctk.CTk()
root.title("INVENTORY MANAGEMENT SYSTEM | Developed by Priyansh Tiwari")
root.iconbitmap("main.ico")  # ✅ Set icon for the main app
root.withdraw()  # ✅ Hide until login succeeds

# ✅ Center the window
def center_window(window, width=1024, height=720):
    screen_width = window.winfo_screenwidth()
    screen_height = window.winfo_screenheight()
    x = (screen_width - width) // 2
    y = (screen_height - height) // 2
    window.geometry(f"{width}x{height}+{x}+{y}")

center_window(root)

# ✅ Create a single database instance
db = Database()

def show_page(page_name):
    """Switch between different pages in the application."""
    for widget in root.winfo_children():
        widget.destroy()  # Clear the current page

    if page_name == "inventory":
        InventoryManagement(root, show_page, db).pack(fill="both", expand=True)  
    elif page_name == 'Stock Alerts':
        StockAlert(root, show_page, db).pack(fill="both", expand=True)  
    elif page_name == "about":
        AboutUs(root, show_page).pack(fill="both", expand=True)  
    else:
        dashboard = Dashboard(root, show_page)
        dashboard.pack(fill="both", expand=True)
        dashboard.update_stats()  # ✅ Force stats refresh


print("Database connection successful!")

def start_main_app():
    """Opens the main application window after successful login"""
    root.deiconify()  # ✅ Show main window after login
    show_page("dashboard")  # ✅ Start with the dashboard
    # root.mainloop()  # ✅ Run the event loop

