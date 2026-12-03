"""Constants of the Meal Planner integration."""

DOMAIN = "meal_planner"
EVENT = "meal_planner_updated"

RECIPES_FILE = "meal_planner_recipes.json"
PLANNING_FILE = "meal_planner_planning.json"
SHOPPING_FILE = "meal_planner_shopping.json"
FIXED_PRODUCTS_FILE = "meal_planner_fixed_products.json"
DATA_FILES = (RECIPES_FILE, PLANNING_FILE, SHOPPING_FILE, FIXED_PRODUCTS_FILE)

# Copy of the data files as they were before v3 (made once, never overwritten).
BACKUP_DIR = "meal_planner_backup_v2"

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MEAL_TYPES = ["breakfast", "lunch", "dinner"]

RECIPE_FIELDS = ("name", "description", "category", "tags", "prep_time",
                 "cook_time", "servings", "difficulty", "image",
                 "source_url", "ingredients", "steps", "last_cooked",
                 "rating", "favourite")
ITEM_FIELDS = ("name", "amount", "unit", "shop_category", "checked")

CARD_URL = "/meal_planner/meal-planner-card.js"
MAX_REDIRECTS = 5
