package x

func settle(db *gorm.DB) error {
	tx := db.Begin()
	if err := tx.Commit().Error; err != nil {
		return err
	}
	return nil
}
