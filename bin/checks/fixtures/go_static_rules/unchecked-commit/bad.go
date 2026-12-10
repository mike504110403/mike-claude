package x

func settle(db *gorm.DB) error {
	tx := db.Begin()
	tx.Commit()
	return nil
}
