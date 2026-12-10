package x

func groupQuery(db *gorm.DB, g string) *gorm.DB {
	return db.Raw("SELECT id FROM users WHERE FIND_IN_SET(?, allowed_groups) > 0", g)
}
