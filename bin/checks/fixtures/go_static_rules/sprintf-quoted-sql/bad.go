package x

func groupQuery(g string) string {
	return fmt.Sprintf("SELECT id FROM users WHERE FIND_IN_SET('%s', allowed_groups) > 0", g)
}
