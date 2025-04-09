import datetime
import sqlite3

class Database:
    def __init__(self, db_name='inventory.db'):
        self.conn = sqlite3.connect(db_name)  # Connect to the database
        self.cursor = self.conn.cursor()
        self.create_table()

    def create_table(self):
        """Create the MEDICINES table if it doesn't exist."""
        self.cursor.execute(
            '''CREATE TABLE IF NOT EXISTS MEDICINES (
                ID INTEGER PRIMARY KEY AUTOINCREMENT,
                NAME TEXT NOT NULL,
                BATCH_NO TEXT NOT NULL,
                FORM TEXT NOT NULL,
                MANUFACTURED_DATE TEXT,
                EXPIRY_DATE TEXT NOT NULL,
                PRICE REAL,
                QUANTITY INTEGER
            )'''
        )
        self.conn.commit()

    def add_medicine(self, name, batch_no, form, manufactured_date, expiry_date, price, quantity):
        """Add a new medicine to the database."""
        self.cursor.execute('''INSERT INTO MEDICINES (NAME, BATCH_NO, FORM, MANUFACTURED_DATE, EXPIRY_DATE, PRICE, QUANTITY)
                              VALUES (?, ?, ?, ?, ?, ?, ?)''',
                           (name, batch_no, form, manufactured_date, expiry_date, price, quantity))
        self.conn.commit()

    def fetch_medicines(self):
        """Fetch all medicines from the database."""
        self.cursor.execute('SELECT * FROM MEDICINES')
        return self.cursor.fetchall()

    def fetch_statistics(self):
        """Fetch total medicines, low stock count, and expired medicines count."""
        current_date = datetime.datetime.today().strftime("%Y-%m-%d")  # ✅ Use YYYY-MM-DD for comparison

        query = """
        SELECT 
            COUNT(*) AS total_medicines,
            SUM(CASE WHEN QUANTITY < 5 THEN 1 ELSE 0 END) AS low_stock,
            SUM(CASE WHEN 
                SUBSTR(EXPIRY_DATE, 7, 4) || '-' || SUBSTR(EXPIRY_DATE, 4, 2) || '-' || SUBSTR(EXPIRY_DATE, 1, 2) <= ? 
            THEN 1 ELSE 0 END) AS expired_medicines
        FROM MEDICINES;
        """

        self.cursor.execute(query, (current_date,))
        return self.cursor.fetchone()  # ✅ Returns (total_medicines, low_stock, expired_medicines)


    def update_medicine(self, med_id, name, batch_no, form, manufactured_date, expiry_date, price, quantity):
        """Update an existing medicine in the database."""
        self.cursor.execute('''UPDATE MEDICINES 
                              SET NAME = ?, BATCH_NO = ?, FORM = ?, 
                                  MANUFACTURED_DATE = ?, EXPIRY_DATE = ?, 
                                  PRICE = ?, QUANTITY = ? 
                              WHERE ID = ?''', 
                           (name, batch_no, form, manufactured_date, expiry_date, price, quantity, med_id))
        self.conn.commit()

    def delete_medicine(self, med_id):
        """Delete a medicine from the database."""
        self.cursor.execute('DELETE FROM MEDICINES WHERE ID = ?', (med_id,))
        self.conn.commit()

    def search_medicine(self, search_term):
        """Search medicine by ID or Name and return full record."""
        self.cursor.execute(
            '''SELECT * FROM MEDICINES WHERE ID = ? OR NAME LIKE ?''', 
            (search_term, f"%{search_term}%")
        )
        result = self.cursor.fetchall()  # ✅ Always return a list

        if result:
            return result
        return []  # ✅ Return empty list if no record found


    def search_medicine_by_id(self, med_id):
        """Fetch medicine by exact ID match."""
        self.cursor.execute("SELECT * FROM MEDICINES WHERE ID = ?", (med_id,))
        return self.cursor.fetchall()

    def close(self):
        """Close the database connection."""
        self.conn.close()